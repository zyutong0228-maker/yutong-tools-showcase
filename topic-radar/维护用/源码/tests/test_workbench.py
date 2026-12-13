"""C1 模拟测试。HTTP 请求走内存，不启动微信、下载器或端口。"""

import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

HELPER = Path(__file__).resolve().parents[1] / "helper"
sys.path.insert(0, str(HELPER))
COMPANY = "https://company-mac.local:8765"
LOCAL = "http://127.0.0.1:8766"
INPUT = {"keywords": ["升学"], "days": 30, "limit": 2, "sort": "forward"}


def setUpModule():
    # test_wxc 导入时设置模拟地址。发现测试时不提前加载 wxc。
    import no_gui_guard
    no_gui_guard.install()
    global server, workbench, radar, service, storage, tasks, _team_test_dir, _team_env_before
    _team_test_dir = tempfile.TemporaryDirectory(prefix="wxc-existing-tests-team-")
    _team_env_before = os.environ.get("WXC_TEAM_DATA_DIR")
    os.environ["WXC_TEAM_DATA_DIR"] = _team_test_dir.name
    import server
    import workbench
    import storage
    import tasks
    from wxc import radar, service

def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()
    if _team_env_before is None:
        os.environ.pop("WXC_TEAM_DATA_DIR", None)
    else:
        os.environ["WXC_TEAM_DATA_DIR"] = _team_env_before
    _team_test_dir.cleanup()


class MemoryConnection:
    def __init__(self, incoming):
        self.incoming = io.BytesIO(incoming)
        self.output = io.BytesIO()

    def settimeout(self, _seconds):
        pass

    def makefile(self, *_args):
        return self.incoming

    def sendall(self, data):
        self.output.write(data)


class HttpTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.confirm = mock.Mock(return_value=True)
        self.app = workbench.Workbench(temp, confirm=self.confirm)
        self.listener = SimpleNamespace(app=self.app,
                                        host_header="127.0.0.1:8766", local_address=LOCAL)

    def request(self, path, origin=LOCAL, token="", data=None, method=None, headers=None):
        fields = {"Host": self.listener.host_header, "X-WXC-Workbench": "1", **(headers or {})}
        if origin is not None:
            fields["Origin"] = origin
        if token:
            fields["Authorization"] = "Bearer " + token
        body = b"" if data is None else json.dumps(data).encode()
        if data is not None:
            fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
        method = method or ("POST" if data is not None else "GET")
        request = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n"
        socket = MemoryConnection(request.encode() + body)
        server.Handler(socket, ("127.0.0.1", 1234), self.listener)
        meta, response = socket.output.getvalue().split(b"\r\n\r\n", 1)
        status = int(meta.split()[1])
        if b"application/json" in meta and response:
            response = json.loads(response)
        return status, meta, response

    def pair(self):
        self.assertEqual(self.request("/api/pair/request", data={})[0], 200)
        origin, code = self.confirm.call_args.args
        self.assertEqual(origin, LOCAL)
        self.assertRegex(code, r"^\d{8}$")
        status, _, data = self.request("/api/pair", data={"code": code})
        self.assertEqual(status, 200)
        return data["token"], code

    def test_wrong_origins_host_and_missing_browser_header(self):
        for origin in (COMPANY, "https://unrelated.local", "http://company-mac.local:8765", "null", None):
            with self.subTest(origin=origin):
                status, headers, _ = self.request("/api/ready", origin=origin)
                self.assertEqual(status, 403)
                self.assertNotIn(b"Access-Control-Allow-Origin", headers)
        self.assertEqual(self.request("/api/ready", headers={"Host": "random.local:8766"})[0], 403)
        self.assertEqual(self.request("/api/ready", headers={"X-WXC-Workbench": "0"})[0], 403)
        self.assertEqual(self.request("/api/ready", origin=None, headers={"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(self.request("/api/ready")[2], {"running": True})
        self.assertEqual(self.request("/api/status")[0], 401)
        self.assertEqual(self.request("/api/search/start", data={"agreed": True})[0], 401)

    def test_local_page_served_and_company_cannot_pair_or_preflight(self):
        from settings import GUIDE_FILE, GUIDE_ROUTE

        status, _, page = self.request("/", origin=None)
        self.assertEqual(status, 200)
        self.assertIn("关键词搜视频", page.decode("utf-8"))
        self.assertIn(LOCAL, self.request("/workbench-config.js")[2].decode("utf-8"))
        self.assertEqual(self.request("/packages/workbench-windows.zip")[0], 404)
        self.assertEqual(self.request(GUIDE_ROUTE, origin=None)[2], GUIDE_FILE.read_bytes())
        self.assertEqual(self.request("/api/pair/request", origin=COMPANY, data={})[0], 403)
        self.confirm.assert_not_called()
        headers = {"Access-Control-Request-Method": "GET",
                   "Access-Control-Request-Headers": "authorization, x-wxc-workbench"}
        status, meta, _ = self.request("/api/status", method="OPTIONS", origin=COMPANY, headers=headers)
        self.assertEqual(status, 403)
        self.assertNotIn(b"Access-Control-Allow-Origin", meta)

    def test_pair_readonly_return_revoke_and_one_time_code(self):
        token, code = self.pair()
        self.assertNotIn(token, self.app.token_file.read_text())
        self.assertEqual(self.request("/api/pair", data={"code": code})[0], 403)
        self.assertEqual(self.request("/api/status", origin=COMPANY, token=token)[0], 403)
        self.app = self.listener.app = workbench.Workbench(self.app.token_file.parent)
        self.assertEqual(self.request("/api/ready")[2], {"running": True})
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": []}) as check:
            self.assertEqual(self.request("/api/status", token=token)[2]["ready"], True)
            check.assert_called_once()
        self.assertEqual(self.request("/api/revoke", token=token, data={})[0], 200)
        self.assertEqual(self.request("/api/status", token=token)[0], 401)

    def test_no_consent_and_reuse_cannot_start_a_second_request(self):
        token, _ = self.pair()
        started = threading.Event()
        with mock.patch.object(workbench.Search, "run", autospec=True, side_effect=lambda _job: started.set()) as run:
            status, _, offer = self.request("/api/search/consent", token=token, data=INPUT)
            self.assertEqual(status, 200)
            self.assertEqual(set(offer), {"ticket"})
            for params in ({}, {"agreed": True}, {"ticket": offer["ticket"], "agreed": False}):
                self.assertEqual(self.request("/api/search/start", token=token, data=params)[0], 403)
            run.assert_not_called()
            params = {"ticket": offer["ticket"], "agreed": True}
            status, _, job = self.request("/api/search/start", token=token, data=params)
            self.assertEqual(status, 200)
            self.assertTrue(started.wait(1))
            run.assert_called_once()
            self.assertEqual(self.request("/api/search/start", token=token, data=params)[0], 403)
            self.assertEqual(self.request("/api/search/progress", token=token, data=job)[0], 200)

    def test_setup_requires_paired_approval_and_rechecks_before_installing(self):
        token, _ = self.pair()
        offered = {"ready": False, "missing": ["downloader", "excel", "script"], "notice": ""}
        before = {"ready": False, "missing": ["downloader", "certificate", "script"], "notice": ""}
        after = {"ready": False, "missing": ["certificate"], "notice": ""}
        with mock.patch.object(workbench, "check_environment", side_effect=[offered, before, after]) as check, \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(workbench, "run_install_part", return_value={}) as install:
            report = self.request("/api/status", token=token)[2]
            self.assertEqual(report["missing"], offered["missing"])
            ticket = report["setupTicket"]
            approved = {"ticket": ticket, "agreed": True, "parts": ["certificate"]}
            self.assertEqual(self.request("/api/setup/start", data=approved)[0], 401)
            self.assertEqual(self.request("/api/setup/start", origin=COMPANY, token=token, data=approved)[0], 403)
            for body in ({}, {"ticket": "wrong", "agreed": True}, {"ticket": ticket, "agreed": False},
                         {"ticket": ticket, "agreed": "true"}):
                self.assertEqual(self.request("/api/setup/start", token=token, data=body)[0], 403)
            install.assert_not_called()
            status, _, started = self.request("/api/setup/start", token=token, data=approved)
            self.assertEqual(status, 200)
            job = next(iter(self.app.setups.values()))
            self.assertTrue(job.done.wait(2))
            self.assertEqual([c.args[0] for c in install.call_args_list], ["downloader", "script"])
            self.assertEqual(check.call_count, 3)
            self.assertEqual(self.request("/api/setup/start", token=token, data=approved)[0], 403)
            result = self.request("/api/setup/progress", token=token, data={"id": started["id"]})[2]
            self.assertTrue(result["done"])
            self.assertEqual(result["report"], after)
            self.assertEqual(self.request("/api/status", token=token)[2], {"setup": result})
            self.assertEqual(self.request("/api/setup/dismiss", token=token, data={"id": started["id"]})[0], 200)

    def test_installation_runs_all_needed_commands_and_reports_partial_failure(self):
        missing = {"ready": False, "missing": ["downloader", "excel", "certificate", "script-update"]}
        remaining = {"ready": False, "missing": ["excel", "certificate"]}
        job = workbench.Setup(tuple(missing["missing"]))
        with mock.patch.object(workbench, "check_environment", side_effect=[missing, remaining]), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(workbench, "run_install_part", side_effect=[
                    {"下载器": "已安装"},
                    workbench.UserError("Excel 镜像全部失败"),
                    workbench.UserError("你取消了系统密码框"),
                    {"安装": True},
                ]) as install:
            job.run()
        self.assertEqual([c.args[0] for c in install.call_args_list],
                         ["downloader", "excel", "certificate", "script-update"])
        result = job.snapshot()
        self.assertTrue(result["done"])
        self.assertEqual(result["report"], remaining)
        self.assertEqual([item["status"] for item in result["items"]], ["done", "failed", "failed", "done"])
        self.assertEqual(result["errors"], ["Excel 组件：Excel 镜像全部失败", "本机通行证：你取消了系统密码框"])


def xlsx_cell_texts(data):
    """用 openpyxl 打开导出表格，按行拼出所有单元格文字。"""
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        lines = []
        for sheet in book.worksheets:
            for row in sheet.iter_rows(values_only=True):
                lines.append("\t".join("" if v is None else str(v) for v in row))
        return "\n".join(lines)
    finally:
        book.close()


def xlsx_raw_xml(data):
    """返回 (表格原始 xml 拼接文本, 把 &#数字; 等编码还原后的文本)。"""
    import html
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        raw = "".join(book.read(n).decode("utf-8") for n in book.namelist() if n.endswith(".xml"))
    return raw, html.unescape(raw)


def fake_entry(wid, age=0, description="升学", title="", forward=1, tags=None):
    from datetime import timedelta
    from wxc.util import now

    return {
        "id": str(wid), "createtime": int((now() - timedelta(days=age)).timestamp()), "forwardCount": forward,
        "contact": {"nickname": "模拟博主", "username": "private-account"},
        "objectDesc": {"description": description, "shortTitle": [{"shortTitle": title}] if title else [],
                       "topics": tags or [], "coverText": "升学", "mediaType": 4,
                       "media": [{"videoPlayLen": 30, "url": "https://example.invalid/signed?token=secret"}]},
    }


def page(works, marker=""):
    return {"wxc_shim": 1, "data": {"objectList": works, "lastBuff": marker,
                                  "objectContinueFlag": bool(marker)}}


def run_radar(pages, keywords=("升学",), max_results=2, folder=None, **options):
    from wxc.util import resolve_range

    start, end = resolve_range(days=30)
    api = mock.Mock()
    api.search_raw.side_effect = pages
    pause = options.pop("checkpoint", None) or mock.Mock()
    with mock.patch.object(radar, "probe", return_value={"可用": True}):
        data = radar.search_videos(keywords, start, end, folder, api=api, checkpoint=pause,
                                   max_results=max_results, **options)
    return data, api, pause


class RadarTests(unittest.TestCase):
    def test_web_stops_after_date_keyword_filter_and_cross_keyword_deduplication(self):
        # 两个词先保底各扫第 1 页，再按「命中数降序 → 转发降序」排列并截取最多 2 条。
        data, api, pause = run_radar([
            page([fake_entry(1, age=31), fake_entry(2, description="封面才有这个词"),
                  fake_entry(3, description="升学·报名", forward=8)]),
            page([fake_entry(3, description="升学·报名", forward=8),
                  fake_entry(4, description="报名", forward=22),
                  fake_entry(5, description="报名", forward=30)], "more"),
        ], keywords=("升学", "报名"))
        self.assertEqual(data["停止原因"], "limit")
        self.assertEqual(list(data["作品"]), ["3", "5"])
        self.assertEqual(data["作品"]["3"]["命中关键词"], ["升学", "报名"])
        self.assertEqual(api.search_raw.call_count, 2)
        self.assertIn(mock.call(3.0), pause.call_args_list)

    def test_20_pages_is_shared_by_all_keywords(self):
        data, api, pause = run_radar(
            [page([fake_entry(i)], f"m{i}") for i in range(1, 11)] + [page([fake_entry(11)])]
            + [page([fake_entry(i, description="报名")], f"m{i}") for i in range(12, 21)],
            keywords=("升学", "报名"), max_results=100,
        )
        self.assertEqual((data["停止原因"], data["翻页数"], len(data["作品"])), ("page_limit", 20, 20))
        self.assertEqual(api.search_raw.call_count, 20)
        self.assertEqual(pause.call_args_list.count(mock.call(3.0)), 19)

    def test_description_short_title_and_topic_match(self):
        data, api, _ = run_radar([page([fake_entry(1, description="主题", title="升学"),
                                        fake_entry(2, description="主题", tags=[{"topicName": "升学"}])])],
                                 max_results=3)
        self.assertEqual(data["停止原因"], "exhausted")
        self.assertEqual(set(data["作品"]), {"1", "2"})
        self.assertEqual(api.search_raw.call_count, 1)

    def test_later_failure_returns_partial_and_hides_signed_url(self):
        data, _, _ = run_radar([page([fake_entry(1)], "more"),
                                {"wxc_shim": 1, "errCode": 10, "errMsg": "bad https://example.invalid/?token=secret"}])
        self.assertEqual(data["停止原因"], "partial")
        self.assertEqual(list(data["作品"]), ["1"])
        self.assertNotIn("secret", json.dumps(data))

    def test_page_disconnect_on_second_page_returns_first_page_partial(self):
        def disconnected(delay=0):
            if delay:
                raise workbench.PageDisconnected("本次搜索已取消或网页已断开。")

        finish = mock.Mock()
        data, api, _ = run_radar(
            [page([fake_entry(1)], "more"), page([fake_entry(2)])],
            checkpoint=disconnected, finish_checkpoint=finish,
        )
        self.assertEqual(data["停止原因"], "partial")
        self.assertEqual(list(data["作品"]), ["1"])
        self.assertEqual(api.search_raw.call_count, 1)
        self.assertIn("网页已断开", " ".join(data["不完整原因"]))
        self.assertTrue(data["网页已断开"])
        self.assertEqual(data["各关键词统计"][0]["说明"], "等待网页响应超时，已保留搜到的作品")
        finish.assert_called_once_with(0)

    def test_account_and_pool_page_disconnect_keep_collected_results(self):
        account_api = mock.Mock()
        account_api.search_raw.return_value = {
            "data": {"infoList": [{"contact": {"username": "u1", "nickname": "升学老师"}}],
                     "lastBuff": "more", "infoContinueFlag": True},
        }

        def disconnected(delay=0):
            if delay:
                raise workbench.PageDisconnected("本次搜索已取消或网页已断开。")

        found = radar.search_accounts("升学", pages=2, api=account_api, checkpoint=disconnected)
        self.assertEqual([item["username"] for item in found["候选账号"]], ["u1"])
        self.assertIn("网页已断开", found["翻页提醒"])
        self.assertEqual(account_api.search_raw.call_count, 1)

        feed_api = radar.Api()
        feed_api.require_channels = mock.Mock()
        feed_api.get = mock.Mock(return_value={"data": {"data": {
            "contact": {"nickname": "升学老师"}, "object": [fake_entry(1)],
            "lastBuffer": "more", "continueFlag": True,
        }}})
        rows, info = feed_api.fetch_feeds("u1", checkpoint=disconnected, pause=3)
        self.assertEqual([str(item["id"]) for item in rows], ["1"])
        self.assertFalse(info["已翻完"])
        self.assertIn("网页已断开", info["提醒"])
        self.assertTrue(info["网页已断开"])
        self.assertEqual(feed_api.get.call_count, 1)

        pool_api = mock.Mock()
        pool_api.fetch_feeds.return_value = (rows, info)
        pooled = radar.search_by_accounts_web(
            ["u1"], None, None, api=pool_api, checkpoint=mock.Mock(), finish_checkpoint=mock.Mock(),
        )
        self.assertEqual(list(pooled["作品"]), ["1"])
        self.assertTrue(pooled["网页已断开"])
        self.assertEqual(pooled["停止原因"], "partial")

    def test_skill_top_keeps_turning_pages_and_picks_by_sort(self):
        with tempfile.TemporaryDirectory() as temp:
            data, api, _ = run_radar([page([fake_entry(1)], "more"),
                                      page([fake_entry(2, forward=20)])],
                                     max_results=None, folder=temp, top=1, no_excel=True)
            self.assertEqual(api.search_raw.call_count, 2)
            results = json.loads(Path(data["雷达结果文件"]).read_text())
            self.assertEqual(results["当前表作品ID"], ["2"])
            self.assertEqual(len(results["作品"]), 2)
            self.assertNotIn("停止原因", results)

    def test_export_current_and_selected_ids_with_original_headers(self):
        from openpyxl import load_workbook
        from wxc import excel

        ids = ["15058123456789012345", "15058123456789012399", "15058123456789012411"]
        data, _, _ = run_radar([page([fake_entry(wid) for wid in ids])], max_results=3)
        with tempfile.TemporaryDirectory() as temp:
            app = workbench.Workbench(temp)
            job = workbench.Search("me", ())
            job.result = data
            job.done.set()
            app.jobs[job.id] = job
            for selected in (ids, ids[1:2]):
                with self.subTest(selected=selected):
                    exported = app.export("me", {"id": job.id, "ids": selected, "sort": "forward"})
                    book = load_workbook(io.BytesIO(exported), read_only=True)
                    for sheet_name in ("按转发量", "按发布日期"):
                        rows = list(book[sheet_name].values)
                        self.assertEqual(list(rows[0]), excel.radar_headers())
                        self.assertEqual({row[12] for row in rows[1:]}, set(selected))
                    book.close()
            with self.assertRaises(workbench.RequestError):
                app.export("me", {"id": job.id, "ids": ["not-a-result"], "sort": "forward"})
            with self.assertRaises(workbench.RequestError):
                app.export("other", {"id": job.id, "ids": ids, "sort": "forward"})

    def test_web_empty_results_explain_out_of_date_range_consistently(self):
        # 1. 全部命中关键词但日期超出范围（含跨关键词去重及仅封面含词的干扰项）
        data, _, _ = run_radar([
            page([fake_entry(1, age=40, description="升学规划"),
                  fake_entry(2, age=45, title="升学报名"),
                  fake_entry(3, age=5, description="只有封面带词")]),
            page([fake_entry(2, age=45, title="升学报名"),
                  fake_entry(4, age=60, description="其他", tags=[{"topicName": "报名"}])]),
        ], keywords=("升学", "报名"), max_results=5)
        self.assertEqual(data["停止原因"], "exhausted")
        self.assertEqual(data["作品"], {})
        self.assertEqual(data["提醒"], "共搜到 3 条，但发布日期都不在范围内")

        job = workbench.Search("me", ())
        job.result = data
        job.done.set()
        snap = job.snapshot()
        self.assertEqual(snap["rows"], [])
        self.assertEqual(snap["note"], "共搜到 3 条，但发布日期都不在范围内")

        # 2. 翻满 20 页仍全部超出日期范围
        paged_data, api, _ = run_radar(
            [page([fake_entry(i, age=40, description="升学")], f"m{i}") for i in range(1, 21)],
            keywords=("升学",), max_results=5,
        )
        self.assertEqual(api.search_raw.call_count, 20)
        self.assertEqual(paged_data["停止原因"], "page_limit")
        self.assertEqual(paged_data["作品"], {})
        self.assertEqual(paged_data["提醒"], "翻到上限（20 页），共搜到 20 条，但发布日期都不在范围内")
        self.assertTrue(paged_data["结果不完整"])
        self.assertEqual(paged_data["不完整原因"], [paged_data["提醒"]])

        # 3. 真无结果及仅封面含词且超出日期的作品，不误报日期原因
        empty_data, _, _ = run_radar([page([])], max_results=5)
        self.assertEqual((empty_data["停止原因"], empty_data["提醒"]), ("exhausted", "微信没有更多结果，共 0 条"))
        cover_only_data, _, _ = run_radar([page([fake_entry(9, age=40, description="无关文案")])], max_results=5)
        self.assertEqual((cover_only_data["停止原因"], cover_only_data["提醒"]), ("exhausted", "微信没有更多结果，共 0 条"))

        # 4. 0 条范围内结果时中途报错仍直接抛错，不误报日期原因
        with self.assertRaises(radar.StructuredUserError):
            run_radar([
                page([fake_entry(1, age=40, description="升学")], "more"),
                {"wxc_shim": 1, "errCode": 10, "errMsg": "bad"},
            ], max_results=5)

        # 5. 排查手册文档与实际程序提示一致
        from settings import GUIDE_FILE
        guide = GUIDE_FILE.read_text(encoding="utf-8")
        self.assertIn("共搜到 X 条，但发布日期都不在范围内", guide)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.job = workbench.Search("me", (["升学"], None, None, 2, "forward"))
        self.enterContext(mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()))
        self.ports = self.enterContext(mock.patch.object(service, "port_open", return_value=False))
        self.start = self.enterContext(mock.patch.object(service, "start", return_value={
            "下载器意外退出时自动恢复网络": True, "pid": 10,
        }))
        self.stop = self.enterContext(mock.patch.object(service, "stop", return_value={"全部正常": True}))
        self.api = self.enterContext(mock.patch.object(workbench, "Api")).return_value
        self.api.channels_connected.return_value = True
        self.enterContext(mock.patch.object(service, "pid_alive", return_value=True))
        self.radar = self.enterContext(mock.patch.object(radar, "search_videos"))
        self.enterContext(mock.patch.object(radar, "probe", return_value={"可用": True, "状态码": "ok", "说明": "ok"}))
        self.enterContext(mock.patch.object(service.time, "sleep"))

    def test_search_failure_retries_recovery_before_finishing(self):
        self.radar.side_effect = service.UserError("分页失败")
        self.stop.side_effect = [OSError("模拟网络检查失败"), {"全部正常": True}]
        self.job.run()
        self.assertTrue(self.job.done.is_set())
        self.assertEqual(self.job.error, "分页失败")
        self.start.assert_called_once_with(owner_pid=os.getpid(), checkpoint=mock.ANY, on_backup=mock.ANY)
        self.assertIn("已结束连接", self.job.recovery)
        self.assertEqual(self.stop.call_args_list, [mock.call(wait_for_exit=True)] * 2)

    def test_downloader_already_running_is_left_alone(self):
        self.ports.return_value = True
        self.job.run()
        self.assertIn("其他任务", self.job.error)
        self.start.assert_not_called()
        self.stop.assert_not_called()

    def test_cancellation_and_lease_expiry_cannot_continue_search(self):
        def cancel(*_args, checkpoint, **_kwargs):
            self.job.cancelled.set()
            checkpoint()

        self.radar.side_effect = cancel
        self.job.run()
        self.stop.assert_called_once()
        self.assertIn("取消", self.job.error)
        expired = workbench.Search("me", ())
        expired.lease = time.monotonic() - 1
        expired.snapshot()
        self.assertGreater(expired.lease, time.monotonic())
        expired.lease = time.monotonic() - 1
        with self.assertRaises(workbench.PageDisconnected):
            expired.checkpoint()

    def test_finishing_30_seconds_without_page_keeps_results_and_recovers(self):
        result = {
            "作品": {"1": {
                "作品ID": "1", "发布日期": "2026-12-01", "发布时间": "2026-12-01T12:00:00+08:00",
                "博主": "模拟博主", "命中关键词": ["升学"], "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
            }},
            "提醒": "微信没有更多结果，共 1 条", "抓取时间": "2026-12-02T12:00:00+08:00",
            "搜索关键词": ["升学"], "各关键词统计": [], "停止原因": "exhausted",
        }
        clock = [time.monotonic()]

        def finished(*_args, **_kwargs):
            clock[0] += 30
            return result

        self.radar.side_effect = finished
        with mock.patch.object(workbench.time, "monotonic", side_effect=lambda: clock[0]):
            self.job.lease = clock[0] + workbench.LEASE_SECONDS
            self.job.run()
            snapshot = self.job.snapshot()
        self.assertEqual(snapshot["error"], "")
        self.assertEqual([row["id"] for row in snapshot["rows"]], ["1"])
        self.assertEqual(snapshot["phase"], "done")
        self.assertIn("已结束连接", snapshot["recovery"])
        self.stop.assert_called_once_with(wait_for_exit=True)

    def test_disconnect_partial_never_waits_for_auto_download_confirmation(self):
        result = {
            "作品": {"1": {
                "作品ID": "1", "发布日期": "2026-12-01", "发布时间": "2026-12-01T12:00:00+08:00",
                "博主": "模拟博主", "命中关键词": ["升学"], "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
            }},
            "提醒": "搜索中途失败，已找到 1 条", "不完整原因": ["本次搜索已取消或网页已断开。"],
            "抓取时间": "2026-12-02T12:00:00+08:00", "搜索关键词": ["升学"], "各关键词统计": [],
            "停止原因": "partial", "网页已断开": True,
        }
        for auto in (False, True):
            with self.subTest(auto=auto), tempfile.TemporaryDirectory() as tmp:
                self.stop.reset_mock()
                app = workbench.Workbench(tmp)
                job = workbench.Search("me", (["升学"], None, None, 1, "forward"))
                self.radar.side_effect = lambda *_args, **_kwargs: result
                with mock.patch.object(app, "download_timing") as timing, \
                        mock.patch.object(app, "_watch_auto_download") as watch:
                    app._run_search_job(job, {"count": 1} if auto else None)
                snapshot = job.snapshot()
                self.assertTrue(snapshot["partial"])
                self.assertEqual([row["id"] for row in snapshot["rows"]], ["1"])
                self.assertFalse(snapshot["autoDownloadPending"])
                self.assertFalse(snapshot["autoDownloadConfirmation"])
                self.assertTrue(job.session_cleaned)
                self.stop.assert_called_once_with(wait_for_exit=True)
                timing.assert_not_called()
                watch.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            self.stop.reset_mock()
            app = workbench.Workbench(tmp)
            job = workbench.Search("me", (["升学"], None, None, 1, "forward"))
            ordinary_partial = {**result, "网页已断开": False}
            self.radar.side_effect = lambda *_args, **_kwargs: ordinary_partial
            with mock.patch.object(workbench.threading, "Thread") as thread:
                app._run_search_job(job, {"count": 1})
            self.assertTrue(job.snapshot()["autoDownloadConfirmation"])
            self.stop.assert_not_called()
            thread.return_value.start.assert_called_once_with()

    def test_last_page_expiry_skips_auto_download_confirmation(self):
        result = {
            "作品": {"1": {
                "作品ID": "1", "发布日期": "2026-12-01", "发布时间": "2026-12-01T12:00:00+08:00",
                "博主": "模拟博主", "命中关键词": ["升学"], "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
            }},
            "提醒": "微信没有更多结果，共 1 条", "抓取时间": "2026-12-02T12:00:00+08:00",
            "搜索关键词": ["升学"], "各关键词统计": [], "停止原因": "exhausted",
        }
        clock = [time.monotonic()]

        def slow_last_page(*_args, **_kwargs):
            clock[0] += 19
            return result

        with tempfile.TemporaryDirectory() as tmp:
            app = workbench.Workbench(tmp)
            job = workbench.Search("me", (["升学"], None, None, 1, "forward"))
            self.radar.side_effect = slow_last_page
            with mock.patch.object(workbench.time, "monotonic", side_effect=lambda: clock[0]), \
                    mock.patch.object(app, "download_timing") as timing, \
                    mock.patch.object(app, "_watch_auto_download") as watch:
                job.lease = clock[0] + workbench.LEASE_SECONDS
                app._run_search_job(job, {"count": 1})
            snapshot = job.snapshot()
            self.assertEqual([row["id"] for row in snapshot["rows"]], ["1"])
            self.assertFalse(snapshot["autoDownloadConfirmation"])
            self.assertFalse(snapshot["autoDownloadPending"])
            self.assertTrue(job.page_disconnected)
            self.assertTrue(job.session_cleaned)
            self.stop.assert_called_once_with(wait_for_exit=True)
            timing.assert_not_called()
            watch.assert_not_called()

    def test_download_confirmation_preparation_preserves_original_page_lease(self):
        result = {
            "作品": {"1": {
                "作品ID": "1", "发布日期": "2026-12-01", "发布时间": "2026-12-01T12:00:00+08:00",
                "博主": "模拟博主", "命中关键词": ["升学"], "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
            }},
            "提醒": "微信没有更多结果，共 1 条", "抓取时间": "2026-12-02T12:00:00+08:00",
            "搜索关键词": ["升学"], "各关键词统计": [], "停止原因": "exhausted",
        }
        clock = [time.monotonic()]

        def last_page_at_17_seconds(*_args, **_kwargs):
            clock[0] += 17
            return result

        def slow_preparation(_count):
            clock[0] += 2
            return {
                "seconds": 10, "secondsPerItem": 10, "downloadConcurrency": 3,
                "lookupInterval": 1, "historyCount": 0, "note": "",
            }

        with tempfile.TemporaryDirectory() as tmp:
            app = workbench.Workbench(tmp)
            job = workbench.Search("me", (["升学"], None, None, 1, "forward"))
            self.radar.side_effect = last_page_at_17_seconds
            with mock.patch.object(workbench.time, "monotonic", side_effect=lambda: clock[0]), \
                    mock.patch.object(app, "download_timing", side_effect=slow_preparation), \
                    mock.patch.object(workbench.threading, "Thread") as thread:
                job.lease = clock[0] + workbench.LEASE_SECONDS
                original_lease = job.lease
                app._run_search_job(job, {"count": 1})
                snapshot = job.snapshot()
            self.assertEqual(job.lease, original_lease)
            self.assertEqual([row["id"] for row in snapshot["rows"]], ["1"])
            self.assertFalse(snapshot["autoDownloadConfirmation"])
            self.assertEqual(job.auto_download_decision, "closed")
            self.assertTrue(job.session_cleaned)
            self.stop.assert_called_once_with(wait_for_exit=True)
            thread.assert_not_called()

    def test_recovery_snapshot_stays_open_until_verified_result(self):
        for recovered in (True, False):
            with self.subTest(recovered=recovered), tempfile.TemporaryDirectory() as tmp:
                app = workbench.Workbench(tmp)
                job = workbench.Search("me", (["升学"], None, None, 1, "forward"))
                job.result = {
                    "作品": {"1": {
                        "作品ID": "1", "发布日期": "2026-12-01", "发布时间": "2026-12-01T12:00:00+08:00",
                        "博主": "模拟博主", "命中关键词": ["升学"],
                        "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
                    }},
                    "提醒": "微信没有更多结果，共 1 条", "抓取时间": "2026-12-02T12:00:00+08:00",
                    "搜索关键词": ["升学"], "各关键词统计": [], "停止原因": "exhausted",
                }
                job.phase = "done"
                job.done.set()
                job.auto_download_limit = 1
                job.network_changed = True
                job.downloader_pid = 10
                during = []

                def verify_recovery():
                    during.append(job.snapshot())
                    return {"全部正常": recovered, "手动处理": "请按提示手动恢复"}

                with mock.patch.object(service, "stop_verified", side_effect=verify_recovery):
                    app._finish_auto_download(job, "closed")
                self.assertEqual(len(during), 1)
                self.assertFalse(during[0]["done"])
                self.assertEqual(during[0]["phase"], "restoring")
                self.assertNotIn("rows", during[0])
                final = job.snapshot()
                self.assertTrue(final["done"])
                self.assertEqual([row["id"] for row in final["rows"]], ["1"])
                if recovered:
                    self.assertIn("已结束连接", final["recovery"])
                    self.assertEqual(final["autoDownloadError"], "")
                else:
                    self.assertIn("未能核对一致", final["recovery"])
                    self.assertIn("未能核对一致", final["autoDownloadError"])

    def test_watcher_failed_or_recovery_failed_is_reported(self):
        self.start.return_value = {"下载器意外退出时自动恢复网络": False}
        self.stop.return_value = {"全部正常": False}
        self.job.run()
        self.radar.assert_not_called()
        self.assertEqual(self.stop.call_count, 2)
        self.assertIn("未能核对一致", self.job.recovery)

    def test_start_failure_cancel_unexpected_exit_and_persisted_warning(self):
        # 1. start() 备份后崩溃：必须执行恢复核对，networkChanged=True
        def fail_after_backup(*_args, on_backup=None, **_kwargs):
            if on_backup:
                on_backup()
            raise service.UserError("下载器启动后马上退出了")

        self.start.side_effect = fail_after_backup
        job1 = workbench.Search("me", (["升学"], None, None, 2, "forward"))
        job1.run()
        snap1 = job1.snapshot()
        self.assertTrue(snap1["networkChanged"])
        self.assertIn("已结束连接", snap1["recovery"])
        self.stop.assert_called_once_with(wait_for_exit=True)

        # 2. 启动前在写备份前发生端口冲突：绝不调用 stop_verified 抢占或结束其他任务，networkChanged=False
        self.stop.reset_mock()
        with tempfile.TemporaryDirectory() as rt_dir:
            rt = Path(rt_dir)
            svc_file = rt / "service.json"
            bak_file = rt / "network-backup.json"
            svc_file.write_text('{"pid": 4321, "下载器": "/other/dl"}', encoding="utf-8")
            bak_file.write_text('{"状态": "待恢复", "设置": {}}', encoding="utf-8")
            self.start.side_effect = service.UserError("2022 或 2023 端口被别的程序占着，但不是能用的下载器。请先关掉占用的程序再试")
            with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}):
                job2 = workbench.Search("me", (["升学"], None, None, 2, "forward"))
                job2.run()
            snap2 = job2.snapshot()
            self.assertFalse(snap2["networkChanged"])
            self.assertEqual(snap2["errorCode"], "downloader_busy")
            self.stop.assert_not_called()
            self.assertIn("4321", svc_file.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(bak_file.read_text(encoding="utf-8"))["状态"], "待恢复")

        self.stop.reset_mock()

        def cancel_during_start(*_args, checkpoint, on_backup=None, **_kwargs):
            if on_backup:
                on_backup()
            job3.cancelled.set()
            checkpoint()

        job3 = workbench.Search("me", (["升学"], None, None, 2, "forward"))
        self.start.side_effect = cancel_during_start
        job3.run()
        snap3 = job3.snapshot()
        self.assertTrue(snap3["networkChanged"])
        self.assertIn("取消", snap3["error"])
        self.stop.assert_called_once_with(wait_for_exit=True)

        # 3. 搜索中途下载器意外退出 + 首次恢复失败持久化警告，仅在真实核对通过后才清掉
        with tempfile.TemporaryDirectory() as state_dir:
            app = workbench.Workbench(state_dir, confirm=mock.Mock(return_value=True))
            self.start.side_effect = None
            self.start.return_value = {"下载器意外退出时自动恢复网络": True, "pid": 88}
            self.stop.return_value = {"全部正常": False}

            def crash_mid_search(*_args, checkpoint, **_kwargs):
                with mock.patch.object(service, "pid_alive", return_value=False):
                    checkpoint()

            self.radar.side_effect = crash_mid_search
            job4 = workbench.Search(
                "me", (["升学"], None, None, 2, "forward"),
                on_recovery_status=app.record_recovery_status,
            )
            job4.run()
            snap4 = job4.snapshot()
            self.assertEqual(snap4["errorCode"], "recovery_failed")
            self.assertIn("未能核对一致", snap4["recovery"])

            pending_env = {"ready": True, "missing": [], "notice": "发现尚待恢复的上网设置。搜索前会先检查原备份。"}
            with mock.patch.object(workbench, "check_environment", return_value=pending_env):
                report = app.status("me")
            self.assertIn("未能核对一致", report["recoveryWarning"])
            self.assertIn("未能核对一致", report["notice"])

            # 无 notice 但尚无已恢复核对记录时，绝不提前清掉恢复告警
            clean_env = {"ready": True, "missing": [], "notice": ""}
            with mock.patch.object(workbench, "check_environment", return_value=clean_env), \
                    mock.patch.object(service, "backup_state", return_value={"状态": "已恢复", "恢复时间": "2000-01-01T00:00:00+08:00"}):
                still_warn = app.status("me")
            self.assertIn("未能核对一致", still_warn["recoveryWarning"])

            # 备份写着已恢复且时间晚于告警，但当前系统设置仍指向采集代理时，依然保留告警
            later_time = "2099-01-01T00:00:00+08:00"
            with mock.patch.object(workbench, "check_environment", return_value=clean_env), \
                    mock.patch.object(service, "backup_state", return_value={"状态": "已恢复", "恢复时间": later_time}), \
                    mock.patch.object(service.network, "snapshot", return_value={"后端": "macos", "服务": {}}), \
                    mock.patch.object(service.network, "points_to_us", return_value=True):
                still_pointed = app.status("me")
            self.assertIn("未能核对一致", still_pointed["recoveryWarning"])

            # 真正恢复并核对不再指向采集代理后，才清掉持久告警
            with mock.patch.object(workbench, "check_environment", return_value=clean_env), \
                    mock.patch.object(service, "backup_state", return_value={"状态": "已恢复", "恢复时间": later_time}), \
                    mock.patch.object(service.network, "snapshot", return_value={"后端": "macos", "服务": {}}), \
                    mock.patch.object(service.network, "points_to_us", return_value=False):
                cleared = app.status("me")
            self.assertEqual(cleared["recoveryWarning"], "")
            self.assertEqual(cleared["notice"], "")

    def test_assistant_watcher_acts_only_on_its_own_downloader(self):
        # 调的是实际看门逻辑，退出状态和下载器停止动作模拟。
        with mock.patch.object(service, "pid_alive", return_value=False), \
                mock.patch.object(service, "service_file", return_value=Path("/nonexistent/service.json")), \
                mock.patch.object(service, "backup_state", return_value={"状态": "待恢复"}), \
                mock.patch.object(service, "read_json", return_value={"pid": 22}) as info:
            service.watch(11, owner_pid=12)
            self.stop.assert_not_called()
            info.return_value = {"pid": 11}
            service.watch(11, owner_pid=12)
            self.stop.assert_called_once_with(wait_for_exit=True)


class LocalBrowserTests(unittest.TestCase):
    def test_second_script_during_repair_preserves_first_offer(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 node 执行网页测试")
        page = HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html"
        harness = r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const elements = new Map();
const element = id => {
  if (!elements.has(id)) {
    const classes = new Set();
    elements.set(id, {style: {}, classList: {
      add: (...names) => names.forEach(name => classes.add(name)), remove: name => classes.delete(name),
      contains: name => classes.has(name),
    }});
  }
  return elements.get(id);
};
let repaired = false;
let finishRepair;
const repairProgress = new Promise(resolve => { finishRepair = resolve; });
let latestTicket;
let repairStarts = 0;
const consents = [];
const drafts = [];
const toasts = [];
const errors = [];
const request = async (path, {data}) => {
  if (path === "tasks/plan") {
    latestTicket = data.ids[0]; // 助手为同一网页只保留最新确认。
    return {asrReady: repaired, needsNetwork: true, ticket: latestTicket, needDownloadCount: 1};
  }
  if (path === "asr/repair/start") {
    repairStarts += 1;
    return {id: "same-repair"};
  }
  if (path === "asr/repair/progress") return repairProgress;
  if (path === "tasks/start") {
    if (data.ticket !== latestTicket) throw new Error("任务确认已失效，请重新提交。");
    drafts.push(data.ticket);
    return {};
  }
  throw new Error(path);
};
const submit = new Function(
  "$", "helperRequest", "mapLiveQuality", "mapLiveLang", "askTaskNetworkConsent", "showToast",
  "showLiveFailure", "refreshLiveTasks", "liveResult", "liveMaterialDir", "liveMaterialDirAnnounced",
  html.slice(html.indexOf("  async function runLiveAsrRepair("), html.indexOf("  async function retryLiveTask("))
    + "return submitLiveTasks;"
)(element, request, () => "standard", () => "mandarin",
  (_, confirm) => new Promise((resolve, reject) => consents.push(() => confirm().then(resolve, reject))),
  text => toasts.push(text), error => errors.push(error.message), async () => {}, {id: "search"}, "", false);
(async () => {
  const first = submit(["first"], "script", "标准 720p", "普通话稿", false, null);
  await new Promise(setImmediate);
  const second = submit(["second"], "script", "标准 720p", "普通话稿", false, null);
  await new Promise(setImmediate);
  repaired = true;
  finishRepair({done: true, percent: 100, report: {ready: true}});
  await new Promise(setImmediate);
  for (const confirm of consents) await confirm();
  assert.deepEqual(drafts, ["first"], `先点的作品应保留，实际报错：${errors.join("、")}`);
  assert.equal(consents.length, 1);
  assert.equal(await first, true);
  assert.equal(await second, false);
  assert.equal(repairStarts, 1);
  assert.ok(toasts.includes("上一条还在等补装，请补装完再点"));
  assert.deepEqual(errors, []);
})().catch(error => { console.error(error); process.exit(1); });
"""
        result = subprocess.run([node, "-e", harness, str(page)], text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_workbench_css_variables_exist(self):
        page = HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html"
        html = page.read_text(encoding="utf-8")
        referenced = set(re.findall(r"\bvar\(\s*(--[\w-]+)", html))
        declared = set(re.findall(r"(?<![\w-])(--[\w-]+)\s*:", html))
        self.assertEqual(referenced - declared, set())
        for bar in ("asr-repair-bar", "update-progress-bar"):
            self.assertRegex(html, rf'id="{bar}"[^>]*background:var\(--cool\)')

    def test_local_browser_only_uses_its_own_address(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 node 执行网页测试")
        page = HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html"
        harness = r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const local = "http://127.0.0.1:8766";
assert.match(html, /if \(!config\)[\s\S]*请先双击「启动工作台助手」，再从它打开的网页使用/);
assert.doesNotMatch(html, /示例|演示|demo/i);

const flowCode = html.slice(html.indexOf("  let assistantReady = false;"),
                            html.indexOf("  async function requestPairing()"));
const load = new Function("config", "fetch", "setTimeout", "clearTimeout", "showEnvironment", "$",
                          "renderKeywordsTab", "closeOnboardingGate", "liveResult", "document", "escapeXml",
                          flowCode + "return {probeLiveEnvironment, savePairing, startSetup, declineSetup, dismissSetup};");

function open({paired = false, fail = false, report = {ready: true}, installed, versionReply} = {}) {
  const requests = [];
  const timers = [];
  const clearedTimers = [];
  const callbacks = [];
  const ui = {};
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, {replaceChildren(...children) { this.children = children; }});
    return elements.get(id);
  };
  const fetch = (url, options) => {
    requests.push({url, options});
    if (fail) return Promise.reject(new TypeError("Failed to fetch"));
    const payload = url === "/api/setup/start" ? installed
      : url === "/api/setup/dismiss" ? {dismissed: true}
      : url === "/api/version-check" ? (versionReply || {hasUpdate: false, checking: false})
      : url === "/api/status" ? report
      : {running: true};
    return Promise.resolve({ok: true, json: async () => payload});
  };
  const show = (status, note, action) => Object.assign(ui, {status, note, action});
  const closed = () => { ui.closed = true; };
  const esc = s => String(s ?? "");
  const flow = load({helper: local}, fetch,
                    (callback, ms) => { timers.push(ms); callbacks.push(callback); return timers.length; },
                    id => { if (id) clearedTimers.push(id); },
                    show, element, () => {}, closed, {}, {createElement: () => ({})}, esc);
  if (paired) flow.savePairing("existing-token");
  return {requests, timers, clearedTimers, callbacks, ui, element, probe: flow.probeLiveEnvironment,
          install: flow.startSetup, decline: flow.declineSetup, dismiss: flow.dismissSetup};
}
async function test() {
  const fresh = open();
  await fresh.probe();
  assert.deepEqual(fresh.requests.map(({url}) => url), ["/api/ready"]);
  assert.equal(fresh.ui.action, "pair");

  const returning = open({paired: true});
  await returning.probe();
  assert.deepEqual(returning.requests.map(({url}) => url), ["/api/ready", "/api/status"]);
  assert.equal(returning.requests[1].options.headers.Authorization, "Bearer existing-token");
  assert.equal("targetAddressSpace" in returning.requests[0].options, false);
  assert.equal(returning.ui.closed, true);

  const slowVer = open({
    paired: true,
    report: {ready: true, versionInfo: {hasUpdate: false, checking: true, downloadUrl: "https://company-mac.local:8765"}},
    versionReply: {hasUpdate: true, checking: false, downloadUrl: "https://company-mac.local:8765"},
  });
  await slowVer.probe();
  assert.equal(slowVer.ui.closed, true);
  assert.equal(slowVer.element("update-banner-link").hidden, true);
  assert.ok(slowVer.timers.includes(800));
  await slowVer.callbacks.at(-1)();
  assert.equal(slowVer.requests.at(-1).url, "/api/version-check");
  assert.equal(slowVer.element("update-banner-link").hidden, false);
  assert.equal(slowVer.element("update-banner-link").href, "https://company-mac.local:8765");

  const stopped = open({fail: true});
  await stopped.probe();
  assert.match(stopped.ui.note, /每 2 秒重查/);
  assert.ok(stopped.timers.includes(2000));

  const missing = {ready:false, missing:["certificate"], setupTicket:"simulated-ticket",
    versionInfo: {hasUpdate: true, checking: false, downloadUrl: "https://company-mac.local:8765"}};
  const setup = open({paired:true, report:missing, installed:{id:"setup-1", done:true, changed:true, report:{ready:true}}});
  await setup.probe();
  assert.equal(setup.element("update-banner-link").hidden, false);
  assert.equal(setup.ui.action, "setup");
  assert.equal(setup.element("ob-cert-warning").hidden, false);
  assert.match(setup.element("ob-missing-tools").children[0].textContent, /通行证.*信任/);
  assert.equal(setup.element("ob-missing-tools").children.length, 1);
  setup.decline();
  await setup.install();
  assert.equal(setup.requests.filter(({url}) => url.startsWith("/api/setup/")).length, 0);
  await setup.probe();
  await setup.install();
  assert.deepEqual(JSON.parse(setup.requests.at(-1).options.body), {ticket:"simulated-ticket", agreed:true});
  await setup.dismiss(true);
  assert.equal(setup.ui.closed, true);
  assert.equal(setup.element("update-banner-link").hidden, false);
  assert.equal(setup.element("update-banner-link").href, "https://company-mac.local:8765");

  const setupSlowVer = open({
    paired: true,
    report: {ready:false, missing:["excel"], setupTicket:"slow-ticket",
      versionInfo: {hasUpdate: false, checking: true, downloadUrl: "https://company-mac.local:8765"}},
    installed: {id:"setup-2", done:true, changed:true, report:{ready:true}},
    versionReply: {hasUpdate: true, checking: false, downloadUrl: "https://company-mac.local:8765"},
  });
  await setupSlowVer.probe();
  const verTimerId = setupSlowVer.timers.length;
  await setupSlowVer.install();
  await setupSlowVer.dismiss(true);
  assert.equal(setupSlowVer.clearedTimers.includes(verTimerId), false);
  await setupSlowVer.callbacks[verTimerId - 1]();
  assert.equal(setupSlowVer.element("update-banner-link").hidden, false);
  assert.equal(setup.element("ob-restart-step").hidden, true);
  assert.match(html, /请完全退出微信再重开[\s\S]*Command\+Q[\s\S]*Windows[\s\S]*右键/);

  const failed = open({paired:true, report:{ready:false, missing:["excel"], setupTicket:"retry-ticket"},
    installed:{done:true, report:{ready:false, missing:["excel"]}, errors:["Excel 组件：安装失败"]}});
  await failed.probe();
  assert.equal(failed.element("ob-cert-warning").hidden, true);
  await failed.install();
  assert.equal(failed.ui.status, "安装没有完成");
  assert.equal(failed.element("ob-guide-step").hidden, false);
  assert.match(html, /把排查手册发给你电脑上的 AI 助手.*维护用\/文档\/工作台排查手册\.md/);
  assert.doesNotMatch(html, /请(?:联系|通知)维护同事/);

  // 验证 20 色分色、多关键词命中数计算、重叠命中标签、分组与「清空结果（保留关键词与输入）」及断开恢复告警
  const colorStart = html.indexOf("  const KW_PALETTE = [");
  const colorEnd = html.indexOf("  const config = window.WXC_WORKBENCH");
  const paletteMod = new Function(html.slice(colorStart, colorEnd) + "return {KW_PALETTE, KW_COLOR_COUNT, kwStyle};")();
  assert.equal(paletteMod.KW_COLOR_COUNT, 20);
  assert.equal(new Set(paletteMod.KW_PALETTE.map(c => c[0])).size, 20);

  const fnStart = html.indexOf("  function splitVideoText(video) {");
  const fnEnd = html.indexOf("  function syncPoolSideTabs()");
  const kwLogicCode = html.slice(fnStart, fnEnd);
  const testEnv = new Function("live", "liveResult", "state", "MOCK_VIDEOS", "BATCH_EXAMPLE", "MAX_SEARCH_PAGES",
    "KW_COLOR_COUNT", "matchDateRange", "keywordPages",
    kwLogicCode + "return {computeMatchedKeywords, sortWebRows, buildHitGroups, buildWordHitCounts, filterKeywordRows};");
  const splitMod = testEnv(true, {rows: [], keywords: []}, {kwSort: "forward"}, [], "批量", 20, 20, () => true, () => []);
  const hitList = splitMod.computeMatchedKeywords({
    desc: "广州小升初备考经验", shortTitle: "KET冲刺", tags: ["#海珠摇号"], coverOcr: "奥数避坑"
  }, ["广州小升初", "ket", "海珠摇号", "奥数避坑"]);
  assert.deepEqual(hitList, ["广州小升初", "ket", "海珠摇号"]);
  const sorted = splitMod.sortWebRows([
    {id: "1", published: "2026-11-20", forward: 500, _hitCount: 1, _matchedKeywords: ["广州中考"]},
    {id: "2", published: "2026-11-19", forward: 10, _hitCount: 2, _matchedKeywords: ["广州中考", "KET"]},
    {id: "3", published: "2026-11-21", forward: 100, _hitCount: 2, _matchedKeywords: ["广州中考", "KET"]},
    {id: "4", published: "2026-11-18", forward: 80, _hitCount: 1, _matchedKeywords: ["KET"]},
  ], "forward");
  assert.deepEqual(sorted.map(x => x.id), ["3", "2", "1", "4"]);
  const groups = splitMod.buildHitGroups(sorted, 2);
  assert.equal(groups.get(2), 2);
  assert.equal(groups.get(1), 2);
  const wordCounts = splitMod.buildWordHitCounts(sorted, ["广州中考", "KET"]);
  assert.deepEqual(wordCounts.map(x => [x.word, x.count]), [["广州中考", 3], ["KET", 3]]);
  assert.deepEqual(splitMod.filterKeywordRows(sorted, null, new Set(["KET"])).map(x => x.id), ["3", "2", "4"]);
  assert.deepEqual(splitMod.filterKeywordRows(sorted, null, new Set(["广州中考", "KET"])).map(x => x.id), ["3", "2"]);
  assert.deepEqual(splitMod.filterKeywordRows(sorted, 1, new Set(["KET"])).map(x => x.id), ["4"]);

  // 验证重叠关键词（如「广州小升初」和「小升初」）在独立命中栏渲染分色命中标签，左侧短标题区保持清爽
  const kwContentCode = html.slice(html.indexOf("  function keywordContent("), html.indexOf("  function taskMedia("));
  const splitTextFn = html.slice(fnStart, html.indexOf("  function computeMatchedKeywords("));
  const kwRenderers = new Function(
    "live", "liveResult", "state", "KW_COLOR_COUNT", "kwStyle", "escapeXml", "durationText",
    splitTextFn + kwContentCode + "return {keywordContent, keywordHitBadges};"
  )(
    true,
    {keywords: ["广州小升初", "小升初"]},
    {keywords: ["广州小升初", "小升初"]},
    paletteMod.KW_COLOR_COUNT,
    paletteMod.kwStyle,
    s => String(s ?? ""),
    s => `${s}s`
  );
  const sampleWork = {
    shortTitle: "广州小升初规划", desc: "广州小升初指南", tags: [], blogger: "模拟", date: "2026-11-26",
    duration: 30, _matchedKeywords: ["广州小升初", "小升初"], _hitCount: 2,
  };
  const leftCardHtml = kwRenderers.keywordContent(sampleWork, 2);
  const rightHitHtml = kwRenderers.keywordHitBadges(sampleWork, 2);
  assert.doesNotMatch(leftCardHtml, /hit-ratio-badge|kw-matched-chip/);
  assert.match(leftCardHtml, /<small>作者<\/small><span class="v-author-line"><span class="blogger-name">模拟<\/span>/);
  assert.match(rightHitHtml, /v-hit-box[\s\S]*命中 2\/2/);
  assert.match(rightHitHtml, /kw-matched-chip[\s\S]*广州小升初[\s\S]*kw-matched-chip[\s\S]*小升初/);
  assert.match(html, /metricGridHtml\(v, sortKey\)/);
  assert.match(html, /function videoHitColumnHtml[\s\S]*keywordHitBadges\(v, totalKws\)/);
  assert.match(html, /class="v-hit-column"/);
  assert.match(html, /data-pool-side="search"/);
  assert.match(html, /data-pool-side="pool"[\s\S]*博主池 <span id="pool-side-count">/);
  assert.doesNotMatch(html, /data-bs=/);

  const clearCode = html.slice(html.indexOf("  function clearKeywordResults() {"), html.indexOf("  function renderBloggersTab()"));
  const clearState = {
    keywords: ["数学", "英语"],
    selectedIds: new Set(["101", "102"]),
    kwHitFilter: 2,
    kwWordFilter: new Set(["数学"]),
    demoCleared: false,
  };
  const clearLiveResult = {rows: [{id: "101"}], note: "完成", id: "job1", keywords: ["数学"], isError: true};
  const clearDom = {
    "kw-capture-time": {textContent: "2026-11-26 10:00:00"},
    "kw-input": {value: "奥数", focused: false, focus() { this.focused = true; }},
  };
  let clearedRendered = false;
  const runClear = new Function("live", "liveResult", "state", "tabSelectedIds", "$", "renderKeywordsTab", "showToast", "resetPage",
    clearCode + "return clearKeywordResults;");
  runClear(true, clearLiveResult, clearState, {keywords:clearState.selectedIds}, id => clearDom[id], () => { clearedRendered = true; }, () => {}, () => {})();
  assert.deepEqual(clearState.keywords, ["数学", "英语"]);
  assert.equal(clearDom["kw-input"].value, "奥数");
  assert.equal(clearState.selectedIds.size, 0);
  assert.equal(clearState.kwHitFilter, null);
  assert.equal(clearState.kwWordFilter.size, 0);
  assert.deepEqual(clearLiveResult.rows, []);
  assert.equal(clearLiveResult.id, "");
  assert.equal(clearDom["kw-capture-time"].textContent, "—");
  assert.equal(clearDom["kw-input"].focused, true);
  assert.equal(clearedRendered, true);
  assert.match(html, /id="conn-popover"[\s\S]*id="open-onboard-btn"[^>]*>重新检查环境/);
  assert.match(html, /const live = true;/);

  // 验证 C2a + U2/U4/U5：重开页面「下载与文稿」页（进行中/已完成）、结果列表状态跳页、跨批不串状态、导表失败阻断出稿并保留勾选
  const c2aUiCode = (
    "\nfunction paginateRows(rows) { return {rows}; }\nfunction paginationHtml() { return ''; }\nfunction metricGridHtml() { return ''; }\nfunction selectionCountHtml() { return ''; }\nfunction syncPageSelectAll() {}\nfunction durationText(v) { return String(v || '—'); }\n" +
    html.slice(html.indexOf("  function getLiveTask("), html.indexOf("  function taskMedia(")) +
    html.slice(html.indexOf("  function thumbImg("), html.indexOf("  function renderVideoThumbs(")) +
    html.slice(html.indexOf("  function renderDownloadsDoneBadges("), html.indexOf("  function renderDownloadsTab(")) +
    html.slice(html.indexOf("  async function exportLive("), html.indexOf("  function closeOnboardingGate(")) +
    "\nconst tabSelectedIds = {keywords:new Set(),bloggers:new Set(),library:new Set()};\nfunction emptyStateHtml(icon, title, description, actions) { return '<div class=\"empty-state\">' + title + description + actions + '</div>'; }\nfunction setHtmlIfChanged(el, html) { el.innerHTML = html; return true; }\nfunction reconcileList(container, entries) { container.innerHTML = entries.map(entry => entry.html).join(''); }\nconst activeTaskKeysSeen = new Set(), oldStoppedTaskKeys = new Set();\nlet liveTaskSnapshotReady = false, liveTaskBatchIds = [];\n"
  );
  const c2aEls = new Map();
  const c2aEl = id => {
    if (!c2aEls.has(id)) c2aEls.set(id, {hidden: true, innerHTML: "", textContent: "", disabled: false, setAttribute() {}, classList: {add() {}, remove() {}, toggle() {}, contains() {return false;}}});
    return c2aEls.get(id);
  };
  let liveTaskMapRef = new Map();
  let liveTaskListRef = [];
  let liveTasksRunningRef = false;
  let liveRecoveryAlertRef = "";
  let liveMaterialDirRef = "";
  let liveMaterialDirAnnouncedRef = false;
  let liveTaskPollTimerRef = null;
  const c2aState = {kwSort: "forward", selectedIds: new Set(["w1", "w2"]), libraryFilter: "", highlightTaskKey: ""};
  const c2aLiveResult = {rows: [], note: "", id: "job-1", keywords: [], isError: false, radarFolder: ""};
  const c2aRequests = [];
  let exportFail = true;
  const c2aMod = new Function(
    "live", "liveResult", "liveTaskMap", "liveTaskList", "liveTasksRunning", "liveRecoveryAlert", "autoProgress",
    "liveMaterialDir", "liveMaterialDirAnnounced", "liveTaskPollTimer", "token", "state",
    "$", "escapeXml", "renderKeywordsTab", "updateCounts", "showToast", "showLiveFailure",
    "helperRequest", "setTimeout", "clearTimeout", "URL", "document",
    c2aUiCode +
    "\nfunction renderDownloadsTab() { renderLiveDownloadsTab(); }\n" +
    "return {getLiveTask, applyLiveTasksPayload, renderLiveTasksPanel, renderLiveRowActions, renderDownloadsDoneBadges, renderDownloadsDoneActions, renderDownloadsActiveActions, getDoneScriptTabs, renderLiveDoneReader, submitLiveTasks};"
  )(
    true, c2aLiveResult, liveTaskMapRef, liveTaskListRef, liveTasksRunningRef, liveRecoveryAlertRef, null,
    liveMaterialDirRef, liveMaterialDirAnnouncedRef, liveTaskPollTimerRef, "tok-1", c2aState,
    c2aEl, s => String(s ?? ""), () => {}, () => {}, () => {}, () => {},
    async (path, opts) => {
      c2aRequests.push({path, opts});
      if (path === "export" && exportFail) throw new Error("export failed");
      if (path === "export") return {size: 10};
      return {ok: true};
    },
    () => 1, () => {},
    {createObjectURL: () => "blob:1", revokeObjectURL: () => {}},
    {createElement: () => ({click() {}}), body: {classList: {add() {}, remove() {}, toggle() {}}}, querySelectorAll: () => []},
  );
  // 1) 重开页面（rows 为空）收到任务和恢复告警后，「下载与文稿」页渲染进行中列表、停止按钮与恢复告警
  c2aMod.applyLiveTasksPayload({
    running: true,
    recoveryAlert: "上网设置未能核对一致。请手动关闭代理",
    materialDir: "/tmp/mat",
    tasks: [{taskKey: "批次A::w1", workId: "w1", radarFolder: "批次A", title: "旧稿件", blogger: "示例讲师", step: "downloading", progress: 40}],
  });
  assert.equal(c2aEl("live-cancel-tasks-btn").hidden, false);
  assert.equal(c2aEl("live-recovery-banner").hidden, false);
  assert.match(c2aEl("dl-active-list").innerHTML, /旧稿件[\s\S]*批次A[\s\S]*下载中 40%/);
  // 恢复告警未清除前，「继续」按钮禁用；清除告警后，「继续」按钮恢复可点
  c2aMod.applyLiveTasksPayload({
    running: false,
    recoveryAlert: "上网设置未能核对一致。请手动关闭代理",
    tasks: [{taskKey: "批次A::w1", workId: "w1", radarFolder: "批次A", title: "旧稿件", blogger: "示例讲师", step: "interrupted", errorCode: "recovery_failed"}],
  });
  assert.match(c2aEl("dl-active-list").innerHTML, /data-live-retry="w1"[^>]*disabled/);
  c2aMod.applyLiveTasksPayload({
    running: false,
    recoveryAlert: "",
    tasks: [{taskKey: "批次A::w1", workId: "w1", radarFolder: "批次A", title: "旧稿件", blogger: "示例讲师", step: "interrupted", errorCode: "recovery_failed"}],
  });
  assert.equal(c2aEl("live-recovery-banner").hidden, true);
  assert.doesNotMatch(c2aEl("dl-active-list").innerHTML, /data-live-retry="w1"[^>]*disabled/);
  c2aMod.applyLiveTasksPayload({
    running: false,
    tasks: [{taskKey: "批次A::w1", workId: "w1", radarFolder: "批次A", title: "旧稿件", blogger: "示例讲师", step: "interrupted", error: "等待网页响应超时，请保持工作台页面开着。"}],
  });
  assert.match(c2aEl("dl-active-list").innerHTML, /等待网页响应超时，请保持工作台页面开着。/);
  assert.match(c2aEl("dl-active-list").innerHTML, /已中断[\s\S]*data-live-retry="w1"[^>]*>继续</);
  // 2) 新搜索（radarFolder 为空）即使包含同 ID 视频也不串用旧批次状态；结果列表中间列按状态显示可点击跳转按钮
  assert.equal(c2aMod.getLiveTask("w1"), null);
  assert.match(
    c2aMod.renderLiveRowActions("w1", {workId: "w1", taskKey: "批次A::w1", step: "downloading", progress: 40}),
    /data-goto-downloads="批次A::w1"[^>]*>处理中 40%/,
  );
  assert.match(
    c2aMod.renderLiveRowActions("w_done", {workId: "w_done", taskKey: "批次A::w_done", step: "done", mode: "video"}),
    /已下载[\s\S]*data-dl-script="w_done"[^>]*>出口播稿/,
  );
  assert.match(
    c2aMod.renderLiveRowActions("w_done", {workId: "w_done", taskKey: "批次A::w_done", step: "done", mode: "script"}),
    /已出稿[\s\S]*data-goto-downloads="批次A::w_done"[^>]*>看文稿/,
  );
  assert.doesNotMatch(c2aMod.renderLiveRowActions("w_done", {workId: "w_done", taskKey: "批次A::w_done", step: "done"}), />查看</);
  assert.match(
    c2aMod.renderLiveRowActions("w_bgm", {workId: "w_bgm", taskKey: "批次A::w_bgm", step: "skipped", errorCode: "no_speech"}),
    /data-goto-downloads="批次A::w_bgm"[^>]*>没有人声/,
  );
  // 2b) 验证 U4「已完成」左侧标签可点击「含需人工核对项」打开文件 & U5 无语音视频显示灰色跳过且不给重试
  const reviewItem = {
    workId: "w_rev", radarFolder: "批次A", step: "done", lang: "普通话", note: "含需人工核对项",
    files: {"普通话稿": "批次A/1/脚本文案.txt", "需人工核对": "批次A/1/识别过程/需人工核对.txt"},
  };
  const reviewBadgeHtml = c2aMod.renderDownloadsDoneBadges(reviewItem);
  assert.match(reviewBadgeHtml, /data-open-file="批次A\/1\/识别过程\/需人工核对\.txt"[^>]*>含需人工核对项/);
  const reviewBtnHtml = c2aMod.renderDownloadsDoneActions(reviewItem);
  assert.match(reviewBtnHtml, /打开文稿[\s\S]*导出 Word \/ txt[\s\S]*重新整理[\s\S]*打开文件夹/);
  const skipItem = {
    workId: "w_bgm", radarFolder: "批次A", step: "skipped", errorCode: "no_speech", note: "没有人声，已跳过",
  };
  c2aMod.applyLiveTasksPayload({running: false, tasks: [skipItem, {step: "failed", workId: "bad"}]});
  assert.match(c2aEl("dl-active-stats").textContent, /失败\/中断 1/);
  assert.match(c2aEl("dl-done-stats").textContent, /无语音跳过 1/);
  const skipBadgeHtml = c2aMod.renderDownloadsDoneBadges(skipItem);
  const skipBtnHtml = c2aMod.renderDownloadsDoneActions(skipItem);
  assert.match(skipBadgeHtml, /没有人声，已跳过/);
  assert.doesNotMatch(skipBtnHtml, /data-live-retry/);
  // 2c) 验证左右分栏阅读器：普通话视频不显示粤语切换，粤语视频才显示普通话/粤语切换，且带一键复制按钮
  const mandarinReader = c2aMod.renderLiveDoneReader({
    workId: "w_zh", radarFolder: "批次A", step: "done", lang: "普通话", title: "普通话稿子", blogger: "示例讲师",
    files: {"普通话稿": "批次A/1/脚本文案.txt", "粤语逐字稿": "批次A/1/粤语逐字稿.txt"},
  });
  assert.match(mandarinReader, /id="dl-copy-script-btn"[^>]*>复制口播全文/);
  assert.doesNotMatch(mandarinReader, /data-reader-lang="cantonese"/);
  const yueReader = c2aMod.renderLiveDoneReader({
    workId: "w_yue", radarFolder: "批次A", step: "done", lang: "粤语", title: "粤语稿子", blogger: "示例讲师",
    files: {"普通话稿": "批次A/2/脚本文案.txt", "粤语逐字稿": "批次A/2/粤语逐字稿.txt"},
  });
  assert.match(yueReader, /data-reader-lang="mandarin"[^>]*>普通话口播稿/);
  assert.match(yueReader, /data-reader-lang="cantonese"[^>]*>粤语逐字稿/);
  assert.ok(c2aRequests.some(r => r.path === "files/read"));
  c2aRequests.length = 0;
  const cacheCode = html.slice(html.indexOf("  let liveFileTextCache ="), html.indexOf("  async function openLiveMaterialFile("));
  let finishOldRead;
  const cacheReader = new Function("live", "token", "state", "helperRequest", cacheCode +
    "return {loadLiveFileText, resetReaderCache, cache: () => liveFileTextCache};")(
    true, "token", {tab: "keywords"}, () => new Promise(resolve => {finishOldRead = resolve;}));
  const stale = cacheReader.loadLiveFileText("同名稿.txt");
  cacheReader.resetReaderCache();
  finishOldRead({content: "旧目录旧稿"});
  await stale;
  assert.equal(cacheReader.cache().size, 0);
  const freshRead = cacheReader.loadLiveFileText("同名稿.txt");
  finishOldRead({content: "新稿"});
  await freshRead;
  assert.equal(cacheReader.cache().get("同名稿.txt"), "新稿");
  // 3) 导表失败时不提交 tasks/plan 与 tasks/start，保留勾选
  await c2aMod.submitLiveTasks(["w1", "w2"], "script", "标准 720p", "普通话稿", true, [{id: "w1"}, {id: "w2"}]);
  assert.deepEqual(c2aRequests.map(r => r.path), ["export"]);
  assert.equal(c2aState.selectedIds.size, 2);

  // 4) 实机模式下「高清原画」在弹窗打开时直接禁用且自动切回「标准 720p」
  const openDlCode = html.slice(html.indexOf("  function parallelDownloadSeconds("), html.indexOf("  function formatAutoSize(")) +
    html.slice(html.indexOf("  function openDownloadModal("), html.indexOf("  function resolveModalExportRows("));
  const dlEls = new Map();
  const dlEl = id => {
    if (!dlEls.has(id)) dlEls.set(id, {hidden: true, textContent: "", innerHTML: "", checked: false, dataset: {}, classList: {add() {}, remove() {}}});
    return dlEls.get(id);
  };
  const origPill = {dataset: {q: "高清原画"}, disabled: false, textContent: "高清原画", classList: {toggle() {}}};
  const stdPill = {dataset: {q: "标准 720p"}, disabled: false, textContent: "标准 720p（推荐）", classList: {active: false, toggle(_c, on) { this.active = on; }}};
  const dlState = {dlQuality: "高清原画"};
  const runOpenDl = new Function(
    "live", "state", "liveMaterialDir", "liveHasAiKey", "$", "showToast", "getVideo", "escapeXml", "document", "liveDownloadTiming",
    openDlCode + "return openDownloadModal;"
  )(
    true, dlState, "/tmp/mat", false, dlEl, () => {}, () => ({title: "T", blogger: "B"}), s => String(s ?? ""),
    {
      querySelector: sel => sel.includes("高清原画") ? origPill : null,
      querySelectorAll: () => [stdPill, origPill],
    },
    {}
  );
  runOpenDl(["w1"], "video", false, null);
  assert.equal(origPill.disabled, true);
  assert.match(origPill.textContent, /暂不可用/);
  assert.equal(dlState.dlQuality, "标准 720p");
  assert.equal(stdPill.classList.active, true);

  // 5) 验证 C2b 博主池页签在实机模式下可用，并正确渲染重名提示、看最近作品、失败汇总与置顶开关
  assert.match(html, /class="nav-tab"\s+data-tab="bloggers"/);
  const poolUiCode = html.slice(html.indexOf("  function bloggerAuthHtml("), html.indexOf("  function renderLiveBloggersTab(")) +
    html.slice(html.indexOf("  function renderLiveBloggersTab("), html.indexOf("  function renderBloggersTab("));
  const poolEls = new Map();
  const poolEl = id => {
    if (!poolEls.has(id)) poolEls.set(id, {hidden: true, textContent: "", innerHTML: "", classList: {toggle() {}},
      append(child) { child.parentNode = this; }});
    return poolEls.get(id);
  };
  const renderLivePoolFn = new Function(
    "state", "liveAccountSearch", "livePoolBloggers", "livePoolSelected", "livePoolResult",
    "$", "escapeXml", "renderVideoRow", "updateCounts", "liveSearchSelected", "liveAccountDirectory",
    "autoProgress", "liveSearch", "pendingAutoDecision", "document", "currentPoolSelection", "poolAccount", "renderListDownloadStatus",
    "accountAvatar", "paginateRows", "paginationHtml", "splitShortRows", "currentPoolRowsBeforeShortFilter", "reconcileList", "setHtmlIfChanged", "videoRowEntry", "fitVideoTags", "autoLeftoverBarHtml",
    poolUiCode + "return renderLiveBloggersTab;"
  )(
    {poolSideTab: "search", poolRightTab: "videos", poolBloggerFilter: "", poolHasRun: true,
      poolDays: 30, poolSort: "forward", poolPerAccountLimit: 50, poolIncludePinned: false},
    {
      keyword: "升学", note: "", partialNote: "",
      accounts: [
        {username: "u1", nickname: "升学示例讲师", auth: "个人认证", bio: "老师简介", similar: true},
        {username: "u2", nickname: "广州升学示例讲师", auth: "机构认证", bio: "机构简介", similar: true},
      ],
    },
    [{username: "u1", nickname: "升学示例讲师", auth: "个人认证", note: "重点号", addedAt: "2026-11-27T10:00:00"}],
    new Set(["u1"]),
    {
      id: "pool-job-1", note: "已拉取 1/2 位博主", isError: true,
      failedBloggers: [{username: "u2", blogger: "广州升学示例讲师", reason: "拉取主页超时"}],
      pinnedOutsideCount: 1, includePinned: false, usernames: ["u1", "u2"], names: {}, range: {days: 30},
      rows: [{id: "pv1", blogger: "升学示例讲师", date: "2026-11-26"}],
    },
    poolEl, s => String(s ?? ""), v => `<div class="mock-row">${v.id}</div>`, () => {},
    new Set(), new Map(), null, null, null,
    {activeElement: null, querySelectorAll: () => [], querySelector: selector => poolEl(selector)},
    () => new Set(["u1"]), username => username === "u1"
      ? {username: "u1", nickname: "升学示例讲师", auth: "个人认证", bio: "老师简介", note: "重点号", similar: true}
      : {username, nickname: "广州升学示例讲师", auth: "机构认证", bio: "机构简介", similar: true},
    () => {}, () => "", rows => ({rows}), () => "", rows => ({rows}),
    () => [{id: "pv1", blogger: "升学示例讲师", date: "2026-11-26"}],
    (container, entries) => { container.innerHTML = entries.map(entry => entry.html).join(""); },
    (el, html) => { el.innerHTML = html; },
    v => ({key: v.id, html: `<div class="mock-row">${v.id}</div>`}), () => {}, () => ""
  );
  renderLivePoolFn();
  assert.match(poolEl("blogger-search-list").innerHTML, /重名\/相似/);
  assert.match(poolEl("blogger-search-list").innerHTML, /老师简介/);
  assert.match(poolEl("blogger-search-list").innerHTML, /个人认证[\s\S]*机构认证/);
  assert.match(poolEl("blogger-search-list").innerHTML, /data-live-view-blogger="u1"[^>]*>看最近作品/);
  assert.match(poolEl("blogger-pool-list").innerHTML, /备注：重点号/);
  assert.doesNotMatch(poolEl("blogger-pool-list").innerHTML, /老师简介/);
  assert.match(poolEl("blogger-pool-list").innerHTML, /个人认证/);
  assert.match(poolEl("blogger-pool-list").innerHTML, /改备注[\s\S]*移出/);
  assert.equal(poolEl("pool-refresh-report").hidden, false);
  assert.match(poolEl("pool-refresh-report").innerHTML, /广州升学示例讲师（拉取主页超时）/);
  assert.doesNotMatch(poolEl("pool-refresh-report").innerHTML, /置顶旧作品|pool-include-pinned-btn/);
  assert.match(poolEl("pool-video-list").innerHTML, /mock-row[\s\S]*pv1/);

  // 6) 验证 C2b 审查 3 项前端修复：出稿更新博主池行、页签勾选隔离、置顶切换保持原日期范围
  let bloggersRefreshedOnTask = 0;
  const c2bTaskMod = new Function(
    "live", "liveResult", "liveTaskMap", "liveTaskList", "liveTasksRunning", "liveRecoveryAlert", "autoProgress",
    "liveMaterialDir", "liveMaterialDirAnnounced", "liveTaskPollTimer", "token", "state",
    "$", "escapeXml", "renderKeywordsTab", "renderBloggersTab", "showToast", "showLiveFailure",
    "helperRequest", "setTimeout", "clearTimeout", "URL", "document",
    c2aUiCode + "return {applyLiveTasksPayload};"
  )(
    true, c2aLiveResult, new Map(), [], false, "", null, "", false, null, "tok-1", c2aState,
    c2aEl, s => String(s ?? ""), () => {}, () => { bloggersRefreshedOnTask += 1; }, () => {}, () => {},
    async () => ({}), () => 1, () => {}, {createObjectURL: () => "", revokeObjectURL: () => {}}, {createElement: () => ({click() {}}), body: {classList: {add() {}, remove() {}, toggle() {}}}, querySelectorAll: () => []}
  );
  c2bTaskMod.applyLiveTasksPayload({running: false, recoveryAlert: "", tasks: []});
  assert.equal(bloggersRefreshedOnTask, 1);

  const switchTabCode = html.slice(html.indexOf("  function switchTab("), html.indexOf("  function renderCurrentTab()"));
  const tabState = {tab: "keywords", selectedIds: new Set(["kw1"])};
  const tabMap = {keywords: tabState.selectedIds, bloggers: new Set(["bp1"])};
  const runSwitchTab = new Function(
    "state", "tabSelectedIds", "document", "renderCurrentTab",
    switchTabCode + "return switchTab;"
  )(tabState, tabMap, {querySelectorAll: () => []}, () => {});
  runSwitchTab("bloggers");
  assert.deepEqual([...tabState.selectedIds], ["bp1"]);
  tabState.selectedIds.add("bp2");
  runSwitchTab("keywords");
  assert.deepEqual([...tabState.selectedIds], ["kw1"]);
  runSwitchTab("bloggers");
  assert.deepEqual([...tabState.selectedIds], ["bp1", "bp2"]);

  const pinRefreshCode = "const autoDownloadState = () => ({enabled:false, insufficient:false, count:0, estimatedBytes:0});\n" +
    "const updateAutoDownloadUI = () => {};\n" + html.slice(
    html.indexOf("  async function requestLivePoolRefresh("),
    html.indexOf("  function mapLiveQuality(")
  );
  const pinCalls = [];
  const pinState = {poolDays: 7, poolDateFrom: "2026-11-20", poolDateTo: "2026-11-27", poolSort: "forward"};
  const pinPoolResult = {
    usernames: ["b1"], names: {b1: "甲"}, includePinned: false,
    range: {days: 30, from: "2026-10-28", to: "2026-11-27"},
  };
  const consentClick = {};
  const pinDom = id => (consentClick[id] ||= {disabled: false, textContent: ""});
  const runPoolRefresh = new Function(
    "liveSearch", "state", "showToast", "$", "helperRequest", "requestWechat",
    "runLiveAccountOrPoolJob", "tabSelectedIds", "livePoolResult", "renderBloggersTab",
    pinRefreshCode + "return requestLivePoolRefresh;"
  )(
    null, pinState, () => {}, pinDom,
    async (path, opts) => { pinCalls.push({path, data: opts.data}); return {ticket: "t-pin"}; },
    () => {}, () => {}, {bloggers: new Set()}, pinPoolResult, () => {}
  );
  await runPoolRefresh(pinPoolResult.usernames, pinPoolResult.names, !pinPoolResult.includePinned, pinPoolResult.range);
  assert.equal(pinCalls[0].path, "pool/refresh/consent");
  assert.equal(pinCalls[0].data.days, 30);
  assert.equal(pinCalls[0].data.includePinned, true);

  // 7) 验证 C2c + U2/U7 界面结构、4 按钮浮动栏、「同时导出表格」与三栏顺序
  assert.match(html, /id="pool-sort-seg"[\s\S]*data-pool-sort="comment"[^>]*>评论最多/);
  assert.match(html, /id="pool-tasks-bar"[\s\S]*id="pool-cancel-tasks-btn"/);
  assert.match(html, /文稿文字会发给 DeepSeek 整理/);
  assert.match(html, /id="export-doc-modal"[\s\S]*data-doc-fmt="docx"[\s\S]*data-doc-fmt="txt"/);
  assert.doesNotMatch(html, /id="dock-export-doc-btn"/);
  assert.doesNotMatch(html, /id="dock-export-script-btn"/);
  assert.match(html, /id="dl-batch-export-doc-btn"/);
  assert.match(html, /data-tab="downloads"[\s\S]*id="nav-downloads-count"/);
  assert.match(html, /id="dl-active-list"[\s\S]*id="dl-done-list"/);
  assert.match(html, /id="dl-also-export"[\s\S]*id="dl-export-scope-row"/);
  assert.match(html, /class="v-actions"[\s\S]*class="v-metrics"/);
  assert.match(html, /\.pool-layout\s*\{[^}]*320px/);
  assert.match(html, /\.blogger-actions/);
  assert.doesNotMatch(html, /id="dl-submitted-modal"/);
  assert.match(html, /id="dl-submitted-notice"[\s\S]*id="close-submitted-notice-btn"[\s\S]*id="goto-downloads-notice-btn"/);
  assert.match(html, /5000/);
  assert.match(html, /\.dl-row-badges[\s\S]*\.dl-done-actions/);
  assert.match(html, /data-export-doc=/);
  assert.match(html, /data-live-repolish=/);
  assert.match(html, /id="top-ai-key-btn"/);
  assert.doesNotMatch(html, /id="tasks-ai-key-btn"/);
  assert.doesNotMatch(html, /自动使用团队密钥/);
  assert.match(html, /id="dl-ai-key-btn"/);
  assert.match(html, /id="ai-key-modal"[\s\S]*type="password"[^>]*id="ai-key-input"/);
  assert.match(html, /id="export-doc-check-box"/);
  assert.match(html, /id="asr-repair-modal"[\s\S]*id="asr-repair-cancel-btn"/);

  const setupItemsCode = html.slice(html.indexOf("  const setupItems ="), html.indexOf("  const delay ="));
  const showSetupItemsCode = html.slice(html.indexOf("  function showSetupItems("), html.indexOf("  function showSetupOffer("));
  const setupList = {replaceChildren(...items) { this.items = items.map(item => item.textContent); }};
  const setupStep = {};
  const showSetupItems = new Function("$", "document", setupItemsCode + showSetupItemsCode + "return showSetupItems;")(
    id => ({"ob-missing-tools": setupList, "ob-tools-step": setupStep})[id], {createElement: () => ({})},
  );
  showSetupItems({missing: ["ffmpeg"]});
  assert.deepEqual(setupList.items, ["视频检查工具，用来确认下载的视频完整、能打开。"]);
  assert.equal(setupStep.hidden, false);
  showSetupItems({missing: ["new-component", "constructor"]});
  assert.deepEqual(setupList.items, ["new-component（需要安装或更新）", "constructor（需要安装或更新）"]);
  assert.equal(setupStep.hidden, false);

  const exportScopeCode = html.slice(
    html.indexOf("  function resolveModalExportRows("),
    html.indexOf("  function refreshTaskRows("),
  );
  const resolveModalExportRows = new Function(exportScopeCode + "return resolveModalExportRows;")();
  const sampleRows = [{id: "w1", title: "A"}, {id: "w2", title: "B"}, {id: "w3", title: "C"}];
  assert.equal(resolveModalExportRows(["w1"], false, "all", sampleRows, () => null), null);
  assert.deepEqual(resolveModalExportRows(["w1"], true, "all", sampleRows).map(r => r.id), ["w1", "w2", "w3"]);
  assert.deepEqual(
    resolveModalExportRows(["w2"], true, "selected", sampleRows, () => null).map(r => r.id),
    ["w2"],
  );

  // 验证第 5 块前端补装：早点取消仍会通知助手取消且绝不自动出稿；补装成功后自动继续出稿；历史重试同样走补装检查
  const asrUiCode = html.slice(
    html.indexOf("  async function runLiveAsrRepair("),
    html.indexOf("  async function openLiveMaterialFile("),
  );
  const makeAsrEnv = (reqImpl) => {
    const els = new Map();
    const el = id => {
      if (!els.has(id)) {
        const classes = new Set(id === "asr-repair-modal" ? ["modal-backdrop"] : []);
        els.set(id, {id, hidden: true, textContent: "", style: {}, disabled: false, classList: {
          add: (...names) => names.forEach(name => classes.add(name)),
          remove: name => classes.delete(name), contains: name => classes.has(name),
        }});
      }
      return els.get(id);
    };
    const mod = new Function(
      "$", "delay", "helperRequest", "showToast", "showLiveFailure",
      "exportLive", "askTaskNetworkConsent", "refreshLiveTasks", "getLiveTask",
      "mapLiveQuality", "mapLiveLang", "livePoolResult", "liveResult", "state",
      "liveMaterialDir", "liveMaterialDirAnnounced",
      asrUiCode + "return {runLiveAsrRepair, submitLiveTasks, retryLiveTask};"
    )(
      el, () => Promise.resolve(), reqImpl, () => {}, () => {},
      async () => true, () => {}, async () => {}, () => ({radarFolder: "批次A"}),
      () => "standard", () => "mandarin", {id: "p1", radarFolder: "批次A"}, {id: "j1", radarFolder: "批次A"},
      {tab: "keywords", selectedIds: new Set()}, "", false,
    );
    return {mod, el};
  };

  // 1) 刚打开弹窗（asr/repair/start 尚未返回）就点取消：返回 id 后立刻补发 asr/repair/cancel，且绝不触发 tasks/start
  const earlyCancelCalls = [];
  let resolveStart;
  const earlyEnv = makeAsrEnv(async (path, opts) => {
    earlyCancelCalls.push(path);
    if (path === "tasks/plan") return {ticket: "t1", needsNetwork: false, asrReady: false, asrMissing: ["FFmpeg"]};
    if (path === "asr/repair/start") return new Promise(r => { resolveStart = () => r({id: "rep-early"}); });
    if (path === "asr/repair/cancel") return {id: "rep-early", done: true, cancelled: true};
    return {ok: true};
  });
  const submitP = earlyEnv.mod.submitLiveTasks(["w1"], "script", "标准 720p", "普通话稿", false, null);
  await Promise.resolve();
  await Promise.resolve();
  await earlyEnv.el("asr-repair-cancel-btn").onclick();
  resolveStart();
  await submitP;
  assert.ok(earlyCancelCalls.includes("asr/repair/cancel"));
  assert.ok(!earlyCancelCalls.includes("tasks/start"));

  const backdropStart = html.indexOf("    const modalBackdrop =");
  const clickBackdrop = new Function("e", html.slice(backdropStart, html.indexOf("\n  });", backdropStart)));
  let failRepair;
  const errorEnv = makeAsrEnv(async path => {
    if (path === "asr/repair/start") return {id: "rep-error"};
    if (path === "asr/repair/progress") return new Promise(resolve => { failRepair = resolve; });
    throw new Error(path);
  });
  const asrModal = errorEnv.el("asr-repair-modal");
  const repairing = errorEnv.mod.runLiveAsrRepair(["FFmpeg"]);
  await Promise.resolve();
  clickBackdrop({target: asrModal});
  assert.ok(asrModal.classList.contains("open"));
  failRepair({done: true, error: "补装失败"});
  assert.equal(await repairing, false);
  assert.equal(errorEnv.el("asr-repair-cancel-btn").textContent, "关闭");
  clickBackdrop({target: asrModal});
  assert.ok(!asrModal.classList.contains("open"));

  // 2) 补装成功后，submitLiveTasks 自动重新 plan 并提交 tasks/start
  const okRepairCalls = [];
  let repairedFlag = false;
  const planSources = [];
  const okEnv = makeAsrEnv(async (path, opts) => {
    if (path === "tasks/plan") planSources.push(opts.data);
    okRepairCalls.push(path);
    if (path === "tasks/plan") return {ticket: "t2", needsNetwork: false, asrReady: repairedFlag, asrMissing: repairedFlag ? [] : ["FFmpeg"]};
    if (path === "asr/repair/start") return {id: "rep-ok"};
    if (path === "asr/repair/progress") { repairedFlag = true; return {id: "rep-ok", done: true, percent: 100, report: {ready: true, missing: [], notice: ""}}; }
    if (path === "tasks/start") return {batchId: "b1", radarFolder: "批次A"};
    return {ok: true};
  });
  await okEnv.mod.submitLiveTasks(["w1"], "script", "标准 720p", "普通话稿", false, null, "历史批次");
  assert.deepEqual(planSources.map(p => [p.radarFolder, p.jobId]), [["历史批次", undefined], ["历史批次", undefined]]);
  assert.ok(okRepairCalls.includes("tasks/start"));

  // 3) 历史任务重试遇到 needsAsrRepair 时共用补装流程，补装完成后自动重试
  const retryRepairCalls = [];
  let retryFixed = false;
  const retryEnv = makeAsrEnv(async (path) => {
    retryRepairCalls.push(path);
    if (path === "tasks/retry") return retryFixed ? {batchId: "b2"} : {needsAsrRepair: true, asrReady: false, asrMissing: ["SenseVoice"]};
    if (path === "asr/repair/start") return {id: "rep-r"};
    if (path === "asr/repair/progress") { retryFixed = true; return {id: "rep-r", done: true, percent: 100, report: {ready: true, missing: [], notice: ""}}; }
    return {ok: true};
  });
  await retryEnv.mod.retryLiveTask("w1", "批次A");
  assert.equal(retryRepairCalls.filter(p => p === "tasks/retry").length, 2);
  assert.ok(retryRepairCalls.includes("asr/repair/start"));

  // 验证 C2c 批量导出：勾选含未出稿/缺稿作品时不悄悄少篇，明确列出缺稿项并让用户选择是否仅导已有稿件
  const expDocCode = html.slice(
    html.indexOf("  const exportDocState ="),
    html.indexOf("  async function repolishLiveTask("),
  ) + html.slice(html.indexOf("  // 导出时让同事自己选"), html.indexOf("  function renderLiveTasksPanel("));
  const expEls = new Map();
  const expEl = id => {
    if (!expEls.has(id)) expEls.set(id, {hidden: true, innerHTML: "", textContent: "", disabled: false, classList: {add() {}, remove() {}}});
    return expEls.get(id);
  };
  const expSent = [];
  const expMod = new Function(
    "$", "escapeXml", "showToast", "URL", "document", "setTimeout", "getLiveTask", "helperRequest",
    expDocCode + "return {exportDocState, evaluateExportDocSelection, refreshExportDocPreview, openExportDocModal, confirmExportDoc};"
  )(
    expEl, s => String(s ?? ""), () => {},
    {createObjectURL: () => "blob:doc", revokeObjectURL: () => {}},
    {createElement: () => ({click() {}}), body: {classList: {add() {}, remove() {}, toggle() {}}}, querySelectorAll: () => []},
    () => 1,
    (wid, _rf) => (wid === "w1" ? {workId: "w1", radarFolder: "批次A", title: "已出稿作品", files: {"普通话稿": "批次A/1/脚本文案.txt", "原始识别稿": "批次A/1/原始识别稿.txt"}} : null),
    async (path, opts) => { expSent.push({path, data: opts.data}); return {size: 12}; },
  );
  expMod.openExportDocModal([
    {workId: "w1", radarFolder: "批次A", title: "已出稿作品"},
    {workId: "w2", radarFolder: "批次A", title: "未出稿作品"},
  ]);
  assert.equal(expEl("export-doc-check-box").hidden, false);
  assert.match(expEl("export-doc-check-box").innerHTML, /未出稿作品.*未出稿/);
  assert.equal(expEl("confirm-export-doc-btn").disabled, false);
  assert.equal(expEl("confirm-export-doc-btn").textContent, "仅导出已有 1 篇");
  // 切换为粤语逐字稿（两条都缺）时禁用导出按钮并列出全部缺稿作品
  expMod.exportDocState.content = "cantonese";
  expMod.refreshExportDocPreview();
  assert.equal(expEl("confirm-export-doc-btn").disabled, true);
  assert.equal(expEl("confirm-export-doc-btn").textContent, "无可导出文稿");
  assert.match(expEl("export-doc-check-box").innerHTML, /已出稿作品.*缺少「粤语逐字稿」/);
  // 切回普通话稿并显式确认后，只导出用户确认的已有 1 篇
  expMod.exportDocState.content = "mandarin";
  expMod.refreshExportDocPreview();
  await expMod.confirmExportDoc();
  assert.equal(expSent.length, 1);
  assert.deepEqual(expSent[0].data.items, [{workId: "w1", radarFolder: "批次A"}]);

  const errModalCode = html.slice(html.indexOf("  function showSearchErrorModal("),
                                  html.indexOf("  function updateSearchProgressModal("));
  const errDom = new Map();
  const errEl = id => {
    if (!errDom.has(id)) {
      const classes = new Set();
      errDom.set(id, {
        classes,
        classList: {add(c) { classes.add(c); }, remove(c) { classes.delete(c); }, toggle() {}},
        replaceChildren(...c) { this.children = c; },
      });
    }
    return errDom.get(id);
  };
  const runErrModal = new Function("$", "document", "forceCloseConsent", "requestLiveSearch", "setSearchStageUI", "liveSearch",
    errModalCode + "return showSearchErrorModal;");
  runErrModal(errEl, {createElement: () => ({})}, () => {}, () => {}, () => {}, null)("连接中断", ["核对"], "unknown");
  assert.equal(errEl("consent-modal").classes.has("open"), true);
  assert.equal(errEl("consent-error-view").hidden, false);
  assert.equal(errEl("cancel-consent-btn").textContent, "我知道了");
  assert.match(errEl("search-err-net-pill").textContent, /恢复状态待核对/);
  assert.match(errEl("search-err-net-pill").className, /warn/);

  assert.match(html, /kw-clear-btn[\s\S]*清空结果/);
  assert.match(html, /search-restart-wechat-btn[\s\S]*帮我重开微信/);
  assert.doesNotMatch(html, /search-reopened-btn|我已重开/);
  assert.match(html, /id="s-stage-4-text"[^>]*>4\. 确认并下载/);
  assert.match(html, /id="s-stage-5"[^>]*>5\. 恢复上网设置/);
  assert.doesNotMatch(html, /\$\("cancel-consent-btn"\)\.onclick/);
  assert.match(html, /if \(!showedFailureModal && !pendingAutoDecision\) forceCloseConsent\(\);/);
  assert.match(html, /id="ob-cert-svg"[\s\S]*<svg/);
  assert.match(html, /id="consent-ask-view"[\s\S]*<svg/);
  assert.match(html, /id="search-wechat-guide"[\s\S]*<svg/);

  // C3：真实模式仍使用助手回报的连接等待与超时，不再有模拟连接分支。
  const clampCode = html.slice(html.indexOf("  function updateSearchProgressModal("),
                               html.indexOf("  function formatAutoSize("));
  const clampDom = new Map();
  const clampEl = id => {
    if (!clampDom.has(id)) clampDom.set(id, {style: {}, classList: {toggle() {}}});
    return clampDom.get(id);
  };
  new Function("$", "setSearchStageUI", "liveSearch", clampCode + "return updateSearchProgressModal;")(clampEl, () => {}, null)({
    phase: "waiting_wechat", needsWechatRestart: true, wechatWaitLimit: 180, wechatWaitElapsed: 185,
  });
  assert.equal(clampEl("search-wait-timer").textContent, "已等待 180 秒 / 上限 180 秒");
  // 还没重开微信、也没发现旧缓存：不露出手动清理按钮
  assert.equal(clampEl("search-clear-cache-btn").hidden, true);
  assert.match(clampEl("search-wechat-steps").innerHTML, /1 分钟后还没开始搜索/);
  assert.match(clampEl("search-wechat-steps").innerHTML, /检测到旧缓存时.*提前出现/);
  new Function("$", "setSearchStageUI", "liveSearch", clampCode + "return updateSearchProgressModal;")(clampEl, () => {}, null)({
    phase: "waiting_wechat", needsWechatRestart: true, wechatWaitLimit: 180, wechatWaitElapsed: 90, cacheClearAvailable: true,
  });
  assert.equal(clampEl("search-clear-cache-btn").hidden, false);
  new Function("$", "setSearchStageUI", "liveSearch", clampCode + "return updateSearchProgressModal;")(clampEl, () => {}, null)({
    phase: "waiting_wechat", needsWechatRestart: false, wechatWaitLimit: 180, wechatWaitElapsed: 16,
    cacheClearSuggested: true, cacheClearAvailable: true,
  });
  assert.equal(clampEl("search-clear-cache-btn").hidden, false);
  assert.match(clampEl("search-wechat-steps").innerHTML, /检测到旧缓存时.*提前出现/);
  new Function("$", "setSearchStageUI", "liveSearch", clampCode + "return updateSearchProgressModal;")(clampEl, () => {}, null)({
    phase: "finishing", stage: "正在整理已搜结果",
  });
  assert.equal(clampEl("search-progress-sub").textContent, "正在整理，已搜结果会保留");
  assert.equal(clampEl("search-progress-headline").textContent, "正在整理已搜结果");
  assert.equal(clampEl("search-progress-bar").className, "progress-fill");
}
test().catch(error => { console.error(error); process.exitCode = 1; });
"""
        result = subprocess.run([node, "-e", harness, str(page)], text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


class DownloadEntryLockTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": temp, "WXC_WORKSPACE": temp}))

    def test_busy_lock_stops_double_click_entry_before_checks(self):
        app = HELPER.parent / "common" / "download_app.py"
        harness = """
import runpy
import sys
from unittest.mock import patch

with patch("wxc.service.check", side_effect=AssertionError("不应检查下载器")):
    runpy.run_path(sys.argv[1], run_name="__main__")
"""
        with service.runtime_lock():
            result = subprocess.run(
                [sys.executable, "-c", harness, str(app)], input="\n", text=True, capture_output=True, timeout=15,
                env=dict(os.environ, PYTHONPATH=str(app.parent)),
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("工作台或技能正在用下载工具，请稍后再试", result.stdout)
        self.assertNotIn("不应检查下载器", result.stdout + result.stderr)

    def test_lock_covers_start_and_cleanup_on_completion_error_and_signal(self):
        import download_app

        def lock_held():
            try:
                with service.runtime_lock():
                    return False
            except service.UserError:
                return True

        def start(**_options):
            events.append(("启动", lock_held()))
            return {"启动": True}

        def stop():
            events.append(("收尾", lock_held()))
            return {"全部正常": True}

        def interrupted():
            download_app.on_signal(download_app.signal.SIGINT, None)

        for interruption, expected_error in [(None, None), (RuntimeError("模拟下载失败"), RuntimeError),
                                             (interrupted, SystemExit)]:
            events = []
            after_start = mock.Mock(side_effect=interruption)

            def run_download():
                download_app.step_start(3)
                after_start()

            with (
                self.subTest(interruption=interruption),
                mock.patch.multiple(download_app, _started_by_us=False, ask_yes=mock.Mock(return_value=True),
                                    run_download=run_download, line=mock.Mock()),
                mock.patch.object(download_app.signal, "signal"),
                mock.patch.object(service, "start", side_effect=start),
                mock.patch.object(service, "stop", side_effect=stop),
            ):
                if expected_error:
                    with self.assertRaises(expected_error):
                        download_app.main()
                else:
                    download_app.main()
                self.assertEqual(events, [("启动", True), ("收尾", True)])
                self.assertFalse(lock_held())


class SiteAndToolsTests(unittest.TestCase):
    def test_tools_check_only_checks_what_c1_needs_without_wechat(self):
        report = {"downloader": {"找到": True, "可执行": True}, "ffmpeg": {"找到": True, "可执行": True}}
        env = {"下载器": {"匹配": True}, "专用证书已生成": True, "专用证书已信任": True,
               "专用证书私钥存在": True, "关键词搜索脚本": {"状态": "已安装"}, "Excel组件": True,
               "当前已指向采集代理": False, "采集代理端口开启": False, "上网设置备份": "没有"}
        with mock.patch.object(workbench.subprocess, "run", side_effect=[
            SimpleNamespace(stdout=json.dumps(report)), SimpleNamespace(stdout=json.dumps(env)),
        ]) as run:
            self.assertEqual(workbench.check_environment(), {"ready": True, "missing": [], "notice": ""})
            self.assertEqual(run.call_args_list[0].args[0][-2:], ["tools", "check"])
            self.assertEqual(run.call_args_list[1].args[0][-1], "--check-env")
            # 电脑忙时单项检查要好几秒，等待不能再是 2.8 秒
            for call in run.call_args_list:
                self.assertGreaterEqual(call.kwargs["timeout"], 10)
        dangling = {**env, "当前已指向采集代理": True, "采集代理端口开启": False}
        with mock.patch.object(workbench.subprocess, "run", side_effect=[
            SimpleNamespace(stdout=json.dumps(report)), SimpleNamespace(stdout=json.dumps(dangling)),
        ]):
            dangling_res = workbench.check_environment()
        self.assertIn("已退出的采集代理", dangling_res["notice"])
        with mock.patch.object(service, "Api") as api, \
                mock.patch.object(service.network, "snapshot", return_value={"后端": "未知"}), \
                mock.patch.object(service, "find_tool", return_value=(None, "")), \
                mock.patch.object(service, "inspect_global_script", return_value={"状态": "已安装"}), \
                mock.patch.object(service, "backup_state", return_value=None), \
                mock.patch.object(service, "legacy_runtimes", return_value=[]), \
                mock.patch.object(service, "cert_paths", return_value=(Path("/nonexistent/ca"), Path("/nonexistent/key"))):
            service.check(offline=True)
            api.assert_not_called()

    def test_slow_environment_check_still_passes(self):
        """11-28 实测：电脑负载高时搜索环境检查要 6.5 秒，旧的 2.8 秒等待会误报失败。"""
        report = json.dumps({"downloader": {"找到": True, "可执行": True}, "ffmpeg": {"找到": True, "可执行": True}})
        env = json.dumps({"下载器": {"匹配": True}, "专用证书已生成": True, "专用证书已信任": True,
                          "专用证书私钥存在": True, "关键词搜索脚本": {"状态": "已安装"}, "Excel组件": True,
                          "当前已指向采集代理": False, "采集代理端口开启": False, "上网设置备份": "没有"})
        real_run = subprocess.run

        def slow_run(cmd, **kwargs):
            out = report if cmd[-1] == "check" else env
            return real_run([sys.executable, "-c", f"import time,sys; time.sleep(3.2); sys.stdout.write({out!r})"], **kwargs)

        with mock.patch.object(workbench.subprocess, "run", side_effect=slow_run):
            self.assertTrue(workbench.check_environment()["ready"])
        page = (Path(__file__).resolve().parents[3] / "工作台原型" / "视频号选题工作台-原型.html").read_text(encoding="utf-8")
        self.assertIn('helperRequest("status", {ms: 25000})', page)

    def test_runtime_lock_releases_and_excludes_second_task(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": temp}):
            with service.runtime_lock():
                with self.assertRaises(service.UserError), service.runtime_lock():
                    self.fail("运行锁可以被同时取得")
            with service.runtime_lock():
                self.assertTrue((Path(temp) / "network-session.lock").exists())

    def test_checks_leave_foreign_script_and_unusable_downloader_out_of_approval(self):
        tools = {"downloader": {"找到": True, "可执行": False}}
        env = {"下载器": {"匹配": False}, "专用证书已生成": False, "专用证书已信任": False,
               "专用证书私钥存在": False, "关键词搜索脚本": {"状态": "存在非本工具脚本"}, "Excel组件": False,
               "openssl": False, "当前已指向采集代理": False, "上网设置备份": "没有"}
        with mock.patch.object(workbench.subprocess, "run", side_effect=[
            SimpleNamespace(stdout=json.dumps(tools)), SimpleNamespace(stdout=json.dumps(env)),
        ]):
            result = workbench.check_environment()
        self.assertEqual(result["missing"], ["ffmpeg", "excel"])
        self.assertEqual(len(result["blocked"]), 3)
        self.assertFalse(result["ready"])

    def load_site(self):
        spec = importlib.util.spec_from_file_location("workbench_site", HELPER / "site.py")
        site = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(site)
        return site

    def test_three_packages_contain_only_local_launcher_code(self):
        from settings import GUIDE_FILE, ROOT, load_config

        site = self.load_site()
        config = load_config()
        typed = {"mac-arm64": ".command", "mac-x86_64": ".command", "windows": ".bat"}
        self.assertEqual(set(site.PACKAGE_PLATFORMS), set(typed))
        with tempfile.TemporaryDirectory() as empty_cache:
            for platform, extension in typed.items():
                with self.subTest(platform=platform):
                    data = site.package(config, platform, cache_dir=empty_cache)
                    self.assertEqual(site.package(config, platform, cache_dir=empty_cache), data)
                    with zipfile.ZipFile(io.BytesIO(data)) as archive:
                        self.assertIsNone(archive.testzip())
                        top = f"视频号选题工作台助手-{platform}"
                        names = archive.namelist()
                        values = json.loads(archive.read(f"{top}/维护用/源码/helper/config.json"))
                        expected_cfg = {k: v for k, v in config.items() if k != "deepseek_key_file"}
                        self.assertEqual(values, expected_cfg)
                        self.assertNotIn("deepseek_key_file", values)
                        self.assertEqual(values["helper_port"], 8766)
                        self.assertNotIn("upstream", values)
                        self.assertNotIn("company_origin", values)
                        self.assertIn(f"{top}/维护用/源码/common/wxc/inject/global.js", names)
                        self.assertIn(f"{top}/维护用/源码/helper/storage.py", names)
                        self.assertIn(f"{top}/维护用/源码/helper/account_lock.py", names)
                        self.assertIn(f"{top}/维护用/源码/helper/tasks.py", names)
                        self.assertIn(f"{top}/工作台原型/视频号选题工作台-原型.html", names)
                        manual = f"{top}/{GUIDE_FILE.relative_to(ROOT).as_posix()}"
                        self.assertEqual(archive.read(manual), GUIDE_FILE.read_bytes())
                        entry = archive.getinfo(f"{top}/启动工作台助手{extension}")
                        build_info = json.loads(archive.read(f"{top}/build-info.json"))
                        self.assertEqual(build_info["版本"], config["package_version"])
                        self.assertEqual(build_info["目标平台"], platform)
                        import updater
                        manifest = json.loads(archive.read(f"{top}/{updater.MANIFEST_PATH}"))
                        packaged = {name[len(top) + 1:] for name in names if name != f"{top}/{updater.MANIFEST_PATH}"}
                        self.assertEqual({item["path"] for item in manifest["files"]}, packaged)
                        for item in manifest["files"]:
                            payload = archive.read(f"{top}/{item['path']}")
                            self.assertEqual(item["size"], len(payload))
                            self.assertEqual(item["sha256"], hashlib.sha256(payload).hexdigest())
                            self.assertEqual(item["version"], config["package_version"])
                            expected_full = platform == "windows" and (
                                item["path"] == "启动工作台助手.bat" or item["path"].startswith("runtime/python/"))
                            self.assertEqual(item["requires_full_package"], expected_full)
                        if extension == ".command":
                            self.assertTrue(entry.external_attr >> 16 & 0o111)
                            reset_info = archive.getinfo(f"{top}/工作台修复-重置运行状态.command")
                            self.assertTrue(reset_info.external_attr >> 16 & 0o111)
                            reset_text = archive.read(reset_info).decode("utf-8")
                            self.assertNotIn("/Users/", reset_text)
                            self.assertNotIn("env start --agree", reset_text)
                        else:
                            script = archive.read(entry).decode("ascii")
                            self.assertIn('py -3 -c "%WXC_START%"', script)
                            self.assertIn("\r\n", script)
                        self.assertFalse(any(any(word in name for word in
                                                 ("视频号素材", ".pem", ".wx-channels", "pairings", "helper/site.py"))
                                             for name in names))

    def _make_full_cache(self, cache_dir, site_mod, setup_tools):
        from settings import FFMPEG_ASSETS, PLATFORM_ASR_WHEELS, PREBUNDLED_WHEELS, PYTHON_ASSETS, WINDOWS_CERT_WHEELS

        cache = Path(cache_dir)
        (cache / "python").mkdir(parents=True, exist_ok=True)
        (cache / "wheels").mkdir(parents=True, exist_ok=True)
        (cache / "ffmpeg").mkdir(parents=True, exist_ok=True)
        (cache / "asr" / setup_tools.SENSEVOICE_MODEL_NAME).mkdir(parents=True, exist_ok=True)
        (cache / "downloader").mkdir(parents=True, exist_ok=True)

        patched_py = {}
        for plat, (py_name, _sha, site_rel) in PYTHON_ASSETS.items():
            py_tar = cache / "python" / py_name
            bin_rel = "python/python.exe" if plat == "windows" else "python/bin/python3.12"
            with tarfile.open(py_tar, "w:gz") as tf:
                info = tarfile.TarInfo(bin_rel)
                data = b"#!/bin/sh\necho py\n"
                info.size = len(data)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(data))
            patched_py[plat] = (py_name, hashlib.sha256(py_tar.read_bytes()).hexdigest(), site_rel)

        patched_wheels = []
        for idx, (whl_name, whl_url, _sha) in enumerate(PREBUNDLED_WHEELS):
            whl_path = cache / "wheels" / whl_name
            mod_name = "openpyxl" if idx == 0 else "et_xmlfile"
            with zipfile.ZipFile(whl_path, "w") as zf:
                zf.writestr(f"{mod_name}/__init__.py", "__version__ = '1.0'\n")
            patched_wheels.append((whl_name, whl_url, hashlib.sha256(whl_path.read_bytes()).hexdigest()))

        patched_asr_wheels = {}
        for plat, items in PLATFORM_ASR_WHEELS.items():
            out_items = []
            for whl_name, whl_url, _sha in items:
                whl_path = cache / "wheels" / whl_name
                mod_name = "sherpa_onnx_core" if "core" in whl_name else ("sherpa_onnx" if "sherpa" in whl_name else "numpy")
                with zipfile.ZipFile(whl_path, "w") as zf:
                    zf.writestr(f"{mod_name}/__init__.py", f"PLATFORM = '{plat}'\n")
                out_items.append((whl_name, whl_url, hashlib.sha256(whl_path.read_bytes()).hexdigest()))
            patched_asr_wheels[plat] = tuple(out_items)

        patched_cert = []
        for name, url, _ in WINDOWS_CERT_WHEELS:
            wheel = cache / "wheels" / name
            with zipfile.ZipFile(wheel, "w") as zf:
                zf.writestr(name.split("-", 1)[0] + "/__init__.py", "")
            patched_cert.append((name, url, hashlib.sha256(wheel.read_bytes()).hexdigest()))

        patched_ffmpeg = {}
        for plat, (ff_name, ff_url, _sha) in FFMPEG_ASSETS.items():
            ff_path = cache / "ffmpeg" / ff_name
            bin_name = "ffmpeg-win-x86_64.exe" if plat == "windows" else f"ffmpeg-{plat}"
            with zipfile.ZipFile(ff_path, "w") as zf:
                zf.writestr(f"imageio_ffmpeg/binaries/{bin_name}", f"#!/bin/sh\necho ffmpeg-{plat}\n".encode("utf-8"))
            patched_ffmpeg[plat] = (ff_name, ff_url, hashlib.sha256(ff_path.read_bytes()).hexdigest())

        patched_sv_files = {}
        for fname in setup_tools.SENSEVOICE_FILES:
            fpath = cache / "asr" / setup_tools.SENSEVOICE_MODEL_NAME / fname
            fpath.write_bytes(f"fake-{fname}".encode("utf-8"))
            patched_sv_files[fname] = hashlib.sha256(fpath.read_bytes()).hexdigest()
        vad_name, _ = setup_tools.VAD_FILE
        vad_path = cache / "asr" / vad_name
        vad_path.write_bytes(b"fake-vad-onnx")
        patched_vad = (vad_name, hashlib.sha256(vad_path.read_bytes()).hexdigest())

        patched_dl = dict(setup_tools.DOWNLOADER_ASSETS)
        for plat in site_mod.PACKAGE_PLATFORMS:
            dl_key = site_mod.DOWNLOADER_PLATFORM_KEYS[plat]
            dl_name, _ = setup_tools.DOWNLOADER_ASSETS[dl_key]
            dl_path = cache / "downloader" / dl_name
            dl_path.write_bytes(f"fake-dl-{plat}".encode("utf-8"))
            patched_dl[dl_key] = (dl_name, hashlib.sha256(dl_path.read_bytes()).hexdigest())

        return {
            "python": patched_py,
            "wheels": tuple(patched_wheels),
            "asr_wheels": patched_asr_wheels,
            "cert_wheels": tuple(patched_cert),
            "ffmpeg": patched_ffmpeg,
            "sv_files": patched_sv_files,
            "vad": patched_vad,
            "downloader": patched_dl,
        }

    def test_company_download_page_serves_only_three_packages_for_http_and_https(self):
        from settings import GUIDE_FILE, GUIDE_ROUTE, PAGE_FILE, ROOT, load_config
        from wxc import setup_tools

        site = self.load_site()
        config = load_config()
        with tempfile.TemporaryDirectory() as cache_dir:
            patched = self._make_full_cache(cache_dir, site, setup_tools)
            with mock.patch.object(site, "PYTHON_ASSETS", patched["python"]), \
                    mock.patch.object(site, "PREBUNDLED_WHEELS", patched["wheels"]), \
                    mock.patch.object(site, "PLATFORM_ASR_WHEELS", patched["asr_wheels"]), \
                    mock.patch.object(site, "WINDOWS_CERT_WHEELS", patched["cert_wheels"]), \
                    mock.patch.object(site, "FFMPEG_ASSETS", patched["ffmpeg"]), \
                    mock.patch.object(setup_tools, "SENSEVOICE_FILES", patched["sv_files"]), \
                    mock.patch.object(setup_tools, "VAD_FILE", patched["vad"]), \
                    mock.patch.object(setup_tools, "DOWNLOADER_ASSETS", patched["downloader"]):
                for company_origin, tls in ((COMPANY.replace("https:", "http:"), None), (COMPANY, mock.Mock())):
                    with self.subTest(origin=company_origin):
                        with mock.patch.object(site, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                            listener = site.create_site(config, company_origin, "127.0.0.1", tls,
                                                        cache_dir=cache_dir, verify_checksum=True)

                        def get(path):
                            conn = MemoryConnection(f"GET {path} HTTP/1.1\r\nHost: {listener.host_header}\r\n\r\n".encode())
                            site.SiteHandler(conn, ("192.168.1.20", 1234), listener)
                            meta, body = conn.output.getvalue().split(b"\r\n\r\n", 1)
                            return int(meta.split()[1]), meta, body

                        status, _, body = get("/")
                        self.assertEqual(status, 200)
                        page = body.decode()
                        self.assertIn("双击「启动工作台助手」", page)
                        self.assertIn("完成首次配对", page)
                        self.assertIn("数据存在自己电脑上", page)
                        self.assertIn(f"<code>{LOCAL}</code>", page)
                        self.assertIn("系统设置 → 隐私与安全性", page)
                        self.assertIn("终端闪一下就没了", page)
                        self.assertIn("被拦的是工作台自带的 Python", page)
                        self.assertIn("已阻止使用“python3.12”", page)
                        self.assertIn("<svg", page)
                        self.assertIn("文件大小", page)
                        self.assertEqual(page.count(config["package_version"]), 3)
                        self.assertIn('Windows<span class="status">未实测</span>', page)
                        self.assertEqual(page.count('<summary>启动包详情与校验值</summary>'), 3)
                        self.assertNotIn("<script", page)
                        self.assertNotIn("Clash", page)
                        self.assertIn(site.VISUAL_GUIDE_ROUTE, page)
                        urls = re.findall(r'href="(/packages/[^"]+)"', page)
                        self.assertEqual(set(urls), set(listener.packages))
                        self.assertEqual(len(urls), 3)
                        for url in urls:
                            result, meta, data = get(url)
                            self.assertEqual(result, 200)
                            self.assertIn(b"application/zip", meta)
                            self.assertIn(hashlib.sha256(data).hexdigest(), page)
                            with zipfile.ZipFile(io.BytesIO(data)) as pkg_zf:
                                self.assertTrue(any(n.endswith("维护用/文档/首次使用图示指南.html") for n in pkg_zf.namelist()))
                        self.assertEqual(get(site.VISUAL_GUIDE_ROUTE)[0], 200)
                        self.assertIn(f'href="{GUIDE_ROUTE}" download', page)
                        result, headers, manual = get(GUIDE_ROUTE)
                        self.assertEqual(result, 200)
                        self.assertIn(b"text/markdown", headers)
                        self.assertIn(b"Content-Disposition: attachment", headers)
                        self.assertEqual(manual, GUIDE_FILE.read_bytes())
                        for path in ("/api/status", "/workbench-config.js", quote("/" + PAGE_FILE)):
                            self.assertEqual(get(path)[0], 404)
                        ver_status, ver_meta, ver_body = get("/api/version")
                        self.assertEqual(ver_status, 200)
                        self.assertIn(b"application/json", ver_meta)
                        self.assertEqual(json.loads(ver_body)["package_version"], config["package_version"])
                        manifest_status, _, manifest_body = get("/api/update/manifest?platform=mac-arm64")
                        self.assertEqual(manifest_status, 200)
                        manifest = json.loads(manifest_body)
                        first_file = manifest["files"][0]
                        file_url = "/api/update/file?platform=mac-arm64&path=" + quote(first_file["path"], safe="")
                        file_status, _, file_body = get(file_url)
                        self.assertEqual(file_status, 200)
                        self.assertEqual(hashlib.sha256(file_body).hexdigest(), first_file["sha256"])
                        for bad_path in ("../site.py", "/etc/passwd", "..\\site.py", "%2e%2e%2fsite.py",
                                         "runtime/python/bin/shortcut.lnk", "维护用/源码/helper/site.py"):
                            bad_url = "/api/update/file?platform=mac-arm64&path=" + quote(bad_path, safe="%")
                            self.assertGreaterEqual(get(bad_url)[0], 400, bad_path)
                        self.assertEqual(get("/api/update/manifest?platform=unknown")[0], 404)
                        self.assertTrue((ROOT / "维护用" / "源码" / "helper" / "site.py").stat().st_mode & 0o111)

    def test_empty_or_corrupt_cache_refuses_incomplete_packages(self):
        from settings import load_config
        from wxc import setup_tools

        site = self.load_site()
        config = load_config()
        with tempfile.TemporaryDirectory() as empty_dir:
            with mock.patch.object(site, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                listener = site.create_site(config, "http://company-mac.local:8765", "127.0.0.1",
                                            cache_dir=empty_dir, verify_checksum=True)
            html = listener.download_page.decode("utf-8")
            self.assertEqual(re.findall(r'href="(/packages/[^"]+)"', html), [])
            self.assertEqual(listener.packages, {})
            self.assertEqual(listener.downloader_assets, {})
            self.assertIn("待准备", html)
            self.assertIn("重启公司下载页服务", html)
            conn = MemoryConnection(f"GET /packages/workbench-mac-arm64.zip HTTP/1.1\r\nHost: {listener.host_header}\r\n\r\n".encode())
            site.SiteHandler(conn, ("192.168.1.20", 1234), listener)
            self.assertIn(b"404", conn.output.getvalue().splitlines()[0])

        with tempfile.TemporaryDirectory() as cache_dir:
            patched = self._make_full_cache(cache_dir, site, setup_tools)
            bad_dl_name = patched["downloader"][("macos", "arm64")][0]
            (Path(cache_dir) / "downloader" / bad_dl_name).write_bytes(b"tampered")
            with mock.patch.object(site, "PYTHON_ASSETS", patched["python"]), \
                    mock.patch.object(site, "PREBUNDLED_WHEELS", patched["wheels"]), \
                    mock.patch.object(site, "PLATFORM_ASR_WHEELS", patched["asr_wheels"]), \
                    mock.patch.object(site, "WINDOWS_CERT_WHEELS", patched["cert_wheels"]), \
                    mock.patch.object(site, "FFMPEG_ASSETS", patched["ffmpeg"]), \
                    mock.patch.object(setup_tools, "SENSEVOICE_FILES", patched["sv_files"]), \
                    mock.patch.object(setup_tools, "VAD_FILE", patched["vad"]), \
                    mock.patch.object(setup_tools, "DOWNLOADER_ASSETS", patched["downloader"]):
                with mock.patch.object(site, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                    listener = site.create_site(config, "http://company-mac.local:8765", "127.0.0.1",
                                                cache_dir=cache_dir, verify_checksum=True)
            self.assertNotIn("/packages/workbench-mac-arm64.zip", listener.packages)
            self.assertIn("/packages/workbench-mac-x86_64.zip", listener.packages)
            self.assertNotIn(f"/assets/downloader/{bad_dl_name}", listener.downloader_assets)


class WindowsLauncherTests(unittest.TestCase):
    def test_windows_tasklist_decodes_gbk_and_checks_pid_and_name(self):
        output = '"wx_video_download.exe","1701","控制台","1","1,024 K"\r\n'.encode("gbk")
        report = subprocess.CompletedProcess("tasklist", 0, stdout=output, stderr=b"")
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(service, "IS_WINDOWS", True), \
                mock.patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                mock.patch.object(subprocess, "run", return_value=report) as run:
            self.assertTrue(service.pid_alive(1701))
            self.assertFalse(service.pid_alive(701))
            self.assertTrue(service._is_ours({"pid": 1701, "下载器": r"C:\工作台\wx_video_download.exe"}))
            self.assertFalse(service._is_ours({"pid": 1701, "下载器": r"C:\工作台\other.exe"}))
        self.assertNotIn("text", run.call_args.kwargs)
        self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)

    def test_windows_certificate_uses_bundled_backend_and_enrolls_current_user(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            cert, key = service.cert_paths(runtime)

            def generate(staged_cert, staged_key):
                staged_cert.write_bytes(b"test certificate")
                staged_key.write_bytes(b"test key")

            with mock.patch.object(service, "IS_WINDOWS", True), \
                    mock.patch.object(service, "ensure_runtime", return_value=runtime), \
                    mock.patch.object(service.shutil, "which", return_value=None), \
                    mock.patch.object(service, "_load_windows_cert_backend"), \
                    mock.patch.object(service, "_generate_cert_with_cryptography", side_effect=generate) as backend, \
                    mock.patch.object(service, "run_command") as run:
                self.assertTrue(service.install_certificate()["新生成"])
                self.assertFalse(service.install_certificate()["新生成"])
            backend.assert_called_once()
            self.assertEqual(cert.read_bytes(), b"test certificate")
            self.assertEqual(key.read_bytes(), b"test key")
            self.assertEqual(run.call_args.args[0], ["certutil", "-user", "-addstore", "Root", str(cert)])

    def test_windows_trust_matches_the_exact_current_certificate(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            cert, _key = service.cert_paths(runtime)
            cert.parent.mkdir()
            der = b"current certificate"
            cert.write_text(service.ssl.DER_cert_to_PEM_cert(der), encoding="ascii")
            with mock.patch.object(service, "IS_MACOS", False), \
                    mock.patch.object(service, "IS_WINDOWS", True), \
                    mock.patch.object(service, "runtime_dir", return_value=runtime), \
                    mock.patch.object(service.ssl, "enum_certificates", create=True,
                                      return_value=[(b"old certificate", "x509_asn", True)]) as list_roots:
                self.assertFalse(service.cert_trusted())
                list_roots.return_value.append((der, "x509_asn", True))
                self.assertTrue(service.cert_trusted())
            self.assertEqual(list_roots.call_args.args, ("ROOT",))

    def test_windows_restores_network_even_when_process_check_fails(self):
        with mock.patch.object(service, "IS_WINDOWS", True), \
                mock.patch.object(service, "read_json", return_value={"pid": 123}), \
                mock.patch.object(service, "backup_state", return_value={"状态": "待恢复"}), \
                mock.patch.object(service, "port_open", return_value=True), \
                mock.patch.object(service, "_is_ours", side_effect=OSError("process check failed")), \
                mock.patch.object(service, "_terminate") as terminate, \
                mock.patch.object(service.time, "sleep"), \
                mock.patch.object(service, "restore_network", return_value={"需要恢复": True, "已恢复并核对一致": True}) as restore:
            result = service.stop(wait_for_exit=True)
        restore.assert_called_once()
        terminate.assert_not_called()
        self.assertTrue(result["上网设置已核对"])
        self.assertFalse(result["全部正常"])
        self.assertNotIn("关掉", result["手动处理"])

    def test_service_file_cleanup_denied_does_not_fail_verified_stop(self):
        record = mock.Mock()
        record.unlink.side_effect = PermissionError("record busy")
        with mock.patch.object(service, "IS_WINDOWS", True), \
                mock.patch.object(service, "service_file", return_value=record), \
                mock.patch.object(service, "read_json", return_value={"pid": 123}), \
                mock.patch.object(service, "backup_state", return_value={"状态": "待恢复"}), \
                mock.patch.object(service, "_is_ours", return_value=True), \
                mock.patch.object(service, "_terminate", return_value=True), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "restore_network", return_value={"需要恢复": True, "已恢复并核对一致": True}):
            self.assertTrue(service.stop_verified()["全部正常"])
        record.unlink.assert_called_once()

    def test_windows_cache_backup_moves_only_video_web_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            appdata = home / "AppData" / "Roaming"
            wechat = appdata / "Tencent" / "Weixin"
            cache = wechat / "radium/web/profiles/multitab_0/Cache"
            chat_db = wechat / "Msg" / "chat.db"
            cache.mkdir(parents=True)
            (cache / "web-index").write_bytes(b"video-only")
            chat_db.parent.mkdir()
            chat_db.write_bytes(b"chat")
            with mock.patch.object(sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                refused = workbench.clear_wechat_web_cache(home_dir=home, backup_root=home / "backup",
                                                          wechat_running_checker=lambda: True)
                moved = workbench.clear_wechat_web_cache(home_dir=home, backup_root=home / "backup",
                                                        wechat_running_checker=lambda: False)
            self.assertTrue(refused["wechatRunning"])
            self.assertEqual(moved["movedCount"], 1)
            self.assertFalse(cache.exists())
            self.assertEqual(chat_db.read_bytes(), b"chat")
            self.assertEqual((Path(moved["backupDir"]) / "multitab_0__Cache/web-index").read_bytes(), b"video-only")

    def test_batch_python_entry_starts_relative_to_the_extracted_package(self):
        launcher = HELPER.parents[2] / "启动工作台助手.bat"
        batch = launcher.read_text(encoding="ascii")
        self.assertIn('pushd "%~dp0"', batch)
        command = re.search(r'^set "WXC_START=(.+)"$', batch, re.MULTILINE)[1]
        with tempfile.TemporaryDirectory(prefix="模拟启动包 ") as directory:
            helper = Path(directory) / "维护用" / "源码" / "helper"
            helper.mkdir(parents=True)
            (helper / "settings.py").write_text("MARKER = 'local only'\n", encoding="ascii")
            (helper / "server.py").write_text(
                'import sys\nfrom settings import MARKER\nprint(MARKER, *sys.argv[1:])\n', encoding="ascii",
            )
            run = subprocess.run([sys.executable, "-c", command], cwd=directory, check=True,
                                 capture_output=True, text=True, timeout=5)
            self.assertEqual(run.stdout.strip(), "local only --open")

    def test_windows_pairing_uses_local_confirmation_and_times_out(self):
        timed_out = subprocess.TimeoutExpired("模拟弹窗", timeout=65)
        responses = [SimpleNamespace(returncode=0), SimpleNamespace(returncode=1), timed_out]
        with mock.patch.object(workbench.sys, "platform", "win32"), \
                mock.patch.object(workbench.subprocess, "run", side_effect=responses) as run:
            self.assertTrue(workbench.local_confirmation(LOCAL, "12345678"))
            self.assertFalse(workbench.local_confirmation(LOCAL, "12345678"))
            self.assertFalse(workbench.local_confirmation(LOCAL, "12345678"))
        args = run.call_args.args[0]
        self.assertEqual(args[:2], [sys.executable, "-c"])
        self.assertIn("MessageBoxW", args[2])
        self.assertIn(LOCAL, args[3])
        self.assertIn("12345678", args[3])
        self.assertEqual(run.call_args.kwargs["timeout"], 65)

    def test_helper_opens_the_local_address_on_a_platform_without_sighup(self):
        signaller = SimpleNamespace(SIGTERM=15, signal=mock.Mock())
        listener = mock.MagicMock()
        listener.__enter__.return_value.local_address = LOCAL
        with mock.patch.object(server, "signal", signaller), \
                mock.patch.object(sys, "argv", ["server.py", "--open"]), \
                mock.patch.object(server, "Workbench") as app, \
                mock.patch.object(server, "create_server", return_value=listener) as create, \
                mock.patch.object(server.webbrowser, "open") as browser:
            server.main()
        create.assert_called_once_with(app.return_value, 8766)
        signaller.signal.assert_called_once_with(15, server.stop_serving)
        browser.assert_called_once_with(LOCAL)
        app.return_value.close.assert_called_once()


class C11UpgradeTests(unittest.TestCase):
    def test_p1_setup_e2e_under_real_runtime_lock_recheck_and_cert_errors(self):
        from wxc import setup_tools

        with tempfile.TemporaryDirectory() as runtime_dir, \
                tempfile.TemporaryDirectory() as state_dir, \
                mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": runtime_dir}):
            confirm = mock.Mock(return_value=True)
            app = workbench.Workbench(state_dir, confirm=confirm, asset_base_url=COMPANY)
            listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

            def req(path, token="", data=None):
                fields = {"Host": listener.host_header, "Origin": LOCAL, "X-WXC-Workbench": "1"}
                if token:
                    fields["Authorization"] = "Bearer " + token
                body = b"" if data is None else json.dumps(data).encode()
                if data is not None:
                    fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
                raw = f"{'POST' if data is not None else 'GET'} {path} HTTP/1.1\r\n" + "".join(
                    f"{k}: {v}\r\n" for k, v in fields.items()
                ) + "\r\n"
                sock = MemoryConnection(raw.encode() + body)
                server.Handler(sock, ("127.0.0.1", 1234), listener)
                meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
                return int(meta.split()[1]), json.loads(resp)

            self.assertEqual(req("/api/pair/request", data={})[0], 200)
            token = req("/api/pair", data={"code": confirm.call_args.args[1]})[1]["token"]

            # 1. 串联 HTTP 请求 → 真实运行锁 → certificate/script 安装 → 复查通过
            missing_cert_script = {"ready": False, "missing": ["certificate", "script"], "notice": ""}
            ready_report = {"ready": True, "missing": [], "notice": ""}

            def fake_cert_ok(cmd, **_kwargs):
                if cmd[0] == "openssl":
                    cert, key = service.cert_paths()
                    cert.parent.mkdir(parents=True, exist_ok=True)
                    cert.write_bytes(b"fake-cert")
                    key.write_bytes(b"fake-key")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with mock.patch.object(workbench, "check_environment", side_effect=[missing_cert_script, missing_cert_script, ready_report]), \
                    mock.patch.object(service, "IS_MACOS", True), \
                    mock.patch.object(service, "IS_WINDOWS", False), \
                    mock.patch.object(service, "IS_LINUX", False), \
                    mock.patch.object(service.shutil, "which", return_value="/usr/bin/openssl"), \
                    mock.patch.object(service.subprocess, "run", side_effect=fake_cert_ok):
                status, report = req("/api/status", token=token)
                self.assertEqual(status, 200)
                st, started = req("/api/setup/start", token=token, data={"ticket": report["setupTicket"], "agreed": True})
                self.assertEqual(st, 200)
                job = next(iter(app.setups.values()))
                self.assertTrue(job.done.wait(3))
                _, snap = req("/api/setup/progress", token=token, data={"id": started["id"]})
                self.assertTrue(snap["done"])
                self.assertEqual(snap["errors"], [])
                self.assertEqual([i["status"] for i in snap["items"]], ["done", "done"])
                self.assertTrue((Path(runtime_dir) / "global.js").is_file())
                req("/api/setup/dismiss", token=token, data={"id": started["id"]})

            # 2. 复查时如果通行证依然未生效且没有抛异常，卡片状态必须同步成 failed
            job_recheck_fail = workbench.Setup(("certificate",))
            with mock.patch.object(workbench, "check_environment", side_effect=[
                {"ready": False, "missing": ["certificate"], "notice": ""},
                {"ready": False, "missing": ["certificate"], "notice": ""},
            ]), mock.patch.object(service, "install_certificate", return_value={"证书": "ok", "安装到": "macOS 登录钥匙串"}):
                job_recheck_fail.run()
            snap_fail = job_recheck_fail.snapshot()
            self.assertEqual(snap_fail["items"][0]["status"], "failed")
            self.assertIn("未被系统信任", snap_fail["errors"][0])

            # 3. 证书命令错因细分：-128 取消、无交互后台、权限拒绝、普通 stderr、超时
            cert, key = service.cert_paths()
            cert.parent.mkdir(parents=True, exist_ok=True)
            cert.write_bytes(b"fake-cert")
            key.write_bytes(b"fake-key")
            cases = [
                (subprocess.CalledProcessError(128, "security", stderr="User canceled (-128)"), ("取消了系统密码框",)),
                (subprocess.CalledProcessError(1, "security", stderr="User interaction is not allowed"), ("无法弹出系统密码框", "⌘Tab")),
                (subprocess.CalledProcessError(1, "security", stderr="Operation not permitted: permission denied"), ("权限受限",)),
                (subprocess.CalledProcessError(1, "security", stderr="sec: keychain foo bar broken"), ("sec: keychain foo bar broken",)),
                (subprocess.TimeoutExpired("security", 120), ("超时", "⌘Tab")),
            ]
            for exc, expected_words in cases:
                with self.subTest(exc=exc), \
                        mock.patch.object(service, "IS_MACOS", True), \
                        mock.patch.object(service, "IS_WINDOWS", False), \
                        mock.patch.object(service, "IS_LINUX", False), \
                        mock.patch.object(service.shutil, "which", return_value="/usr/bin/openssl"), \
                        mock.patch.object(service.subprocess, "run", side_effect=exc):
                    with self.assertRaises(service.UserError) as ctx:
                        service.install_certificate()
                    for word in expected_words:
                        self.assertIn(word, str(ctx.exception))
                    if "sec: keychain foo bar broken" in expected_words:
                        self.assertNotIn("取消了系统密码框", str(ctx.exception))

    def test_p2_first_vs_repeat_wechat_wait_probe_error_and_gentle_restart(self):
        with tempfile.TemporaryDirectory() as state_dir:
            app = workbench.Workbench(state_dir, confirm=mock.Mock(return_value=True))
            self.assertTrue(app.needs_wechat_restart())
            app.mark_wechat_connected()
            self.assertFalse(app.needs_wechat_restart())
            app.mark_script_changed()
            self.assertTrue(app.needs_wechat_restart())

            # 1. 首次接通成功后立刻记录 wechat_connected_ever=True
            job_ok = workbench.Search("me", (["升学"], None, None, 2, "forward"),
                                      needs_wechat_restart=True, on_connected=app.mark_wechat_connected)
            api = mock.Mock()
            api.channels_connected.return_value = True
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.radar, "probe", return_value={"可用": True, "状态码": "ok"}), \
                    mock.patch.object(job_ok, "checkpoint"):
                job_ok._wait_for_wechat_and_probe(api, {"pid": 99})
            self.assertFalse(app.needs_wechat_restart())

            # 2. 日常也是 3 分钟超时分支
            repeat_job = workbench.Search("me", (["升学"], None, None, 2, "forward"), needs_wechat_restart=False)
            repeat_ticks = {"n": 0}

            def repeat_mono():
                repeat_ticks["n"] += 1
                return 0.0 if repeat_ticks["n"] <= 3 else 185.0

            api_idle = mock.Mock()
            api_idle.channels_connected.return_value = False
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.time, "monotonic", side_effect=repeat_mono), \
                    mock.patch.object(repeat_job, "checkpoint"):
                with self.assertRaises(service.UserError) as ctx_repeat:
                    repeat_job._wait_for_wechat_and_probe(api_idle, {"pid": 99})
            self.assertEqual(repeat_job.error_code, "channels_disconnected")
            self.assertIn("3 分钟", str(ctx_repeat.exception))
            self.assertEqual(workbench.REPEAT_WECHAT_WAIT_SECONDS, 180)
            # 2b. 刚连上时搜索入口没准备好：15 秒内只重查不报错，准备好后继续
            warm_job = workbench.Search("me", (["升学"], None, None, 2, "forward"), needs_wechat_restart=False)
            warm_probe = mock.Mock(side_effect=[
                {"可用": False, "状态码": "scene19_unavailable", "说明": "入口未就绪"},
                {"可用": False, "状态码": "scene19_unavailable", "说明": "入口未就绪"},
                {"可用": True, "状态码": "ok"},
            ])
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.radar, "probe", warm_probe), \
                    mock.patch.object(warm_job, "checkpoint"):
                warm_job._wait_for_wechat_and_probe(api, {"pid": 99})
            self.assertEqual(warm_probe.call_count, 3)
            self.assertFalse(warm_job.error_code)
            # 2c. 连上超过 15 秒仍不可用才报错
            late_job = workbench.Search("me", (["升学"], None, None, 2, "forward"), needs_wechat_restart=False)
            late_ticks = iter([0.0, 0.0, 0.0, 0.0, 20.0, 20.0, 20.0, 20.0])
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.time, "monotonic", side_effect=lambda: next(late_ticks, 20.0)), \
                    mock.patch.object(workbench.radar, "probe", return_value={"可用": False, "状态码": "scene19_unavailable", "说明": "入口未就绪"}), \
                    mock.patch.object(late_job, "checkpoint"):
                with self.assertRaises(service.UserError):
                    late_job._wait_for_wechat_and_probe(api, {"pid": 99})
            self.assertEqual(late_job.error_code, "scene19_unavailable")

            # 3. 探活连续 probe_error 单独报错，不伪装成没打开微信
            probe_err_job = workbench.Search("me", (["升学"], None, None, 2, "forward"), needs_wechat_restart=False)
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.radar, "probe", return_value={"可用": False, "状态码": "probe_error", "说明": "响应不是 JSON"}), \
                    mock.patch.object(probe_err_job, "checkpoint"):
                with self.assertRaises(service.UserError) as ctx_probe:
                    probe_err_job._wait_for_wechat_and_probe(api, {"pid": 99})
            self.assertEqual(probe_err_job.error_code, "probe_error")
            self.assertIn("探", str(ctx_probe.exception))

            # 4. 首次 180 秒超时（weChat 探活返回 wechat_restart_required 后自动升级）
            job_180 = workbench.Search("me", (["升学"], None, None, 2, "forward"),
                                       needs_wechat_restart=False, on_connected=app.mark_wechat_connected)
            ticks_180 = {"n": 0}

            def mono_180():
                ticks_180["n"] += 1
                return 0.0 if ticks_180["n"] <= 3 else 185.0

            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench.radar, "probe", return_value={
                        "可用": False, "状态码": "wechat_restart_required", "说明": "还没加载",
                    }), \
                    mock.patch.object(workbench.time, "monotonic", side_effect=mono_180), \
                    mock.patch.object(job_180, "checkpoint"):
                with self.assertRaises(service.UserError) as ctx:
                    job_180._wait_for_wechat_and_probe(api, {"pid": 99})
            self.assertTrue(job_180.needs_wechat_restart)
            self.assertEqual(job_180.error_code, "wechat_restart_required")
            self.assertIn("3 分钟", str(ctx.exception))

            # 5. Mac 温和退出 / 超时 / osascript 拒绝 & Windows 未装路径不盲杀 / 找路径重开
            with mock.patch.object(workbench.sys, "platform", "darwin"), \
                    mock.patch.object(workbench.time, "sleep"), \
                    mock.patch.object(workbench.subprocess, "run", side_effect=[
                        SimpleNamespace(returncode=0),  # pgrep 运行中
                        SimpleNamespace(returncode=1),  # osascript 被拒绝
                    ]):
                refused = workbench.restart_wechat_app()
            self.assertFalse(refused["ok"])
            self.assertIn("Command+Q", refused["message"])

            with mock.patch.object(workbench.sys, "platform", "darwin"), \
                    mock.patch.object(workbench.time, "sleep"), \
                    mock.patch.object(workbench.subprocess, "run", side_effect=[
                        SimpleNamespace(returncode=0),
                        subprocess.TimeoutExpired("osascript", 6),
                    ]):
                timed_out = workbench.restart_wechat_app()
            self.assertFalse(timed_out["ok"])
            self.assertIn("超时", timed_out["message"])

            with mock.patch.object(workbench.sys, "platform", "win32"), \
                    mock.patch.object(workbench, "_find_windows_wechat", return_value=None), \
                    mock.patch.object(workbench.subprocess, "run") as win_run:
                win_missing = workbench.restart_wechat_app()
            self.assertFalse(win_missing["ok"])
            self.assertIn("右键", win_missing["message"])
            win_run.assert_not_called()

            with mock.patch.object(workbench.sys, "platform", "win32"), \
                    mock.patch.object(workbench, "_find_windows_wechat", return_value=Path("Weixin.exe")), \
                    mock.patch.object(workbench, "_win_wechat_running", side_effect=[True, False, False, False]), \
                    mock.patch.object(workbench.time, "sleep"), \
                    mock.patch.object(workbench.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
                    mock.patch.object(workbench.subprocess, "Popen", return_value=SimpleNamespace(poll=lambda: None)) as win_open:
                win_ok = workbench.restart_wechat_app()
            self.assertTrue(win_ok["ok"])
            win_open.assert_called_once()

    def test_p2_restart_wechat_endpoint_auth_and_phase_guard(self):
        with tempfile.TemporaryDirectory() as state_dir:
            confirm = mock.Mock(return_value=True)
            app = workbench.Workbench(state_dir, confirm=confirm)
            listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

            def req(path, origin=LOCAL, token="", data=None):
                fields = {"Host": listener.host_header, "X-WXC-Workbench": "1"}
                if origin:
                    fields["Origin"] = origin
                if token:
                    fields["Authorization"] = "Bearer " + token
                body = b"" if data is None else json.dumps(data).encode()
                if data is not None:
                    fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
                raw = f"{'POST' if data is not None else 'GET'} {path} HTTP/1.1\r\n" + "".join(
                    f"{k}: {v}\r\n" for k, v in fields.items()
                ) + "\r\n"
                sock = MemoryConnection(raw.encode() + body)
                server.Handler(sock, ("127.0.0.1", 1234), listener)
                meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
                return int(meta.split()[1]), json.loads(resp)

            self.assertEqual(req("/api/pair/request", data={})[0], 200)
            code = confirm.call_args.args[1]
            token = req("/api/pair", data={"code": code})[1]["token"]
            self.assertEqual(req("/api/search/restart-wechat", data={"id": "x"})[0], 401)
            self.assertEqual(req("/api/search/restart-wechat", origin=COMPANY, token=token, data={"id": "x"})[0], 403)

            owner = workbench.hashed(token)
            job = workbench.Search(owner, (["升学"], None, None, 2, "forward"))
            app.jobs[job.id] = job
            self.assertEqual(req("/api/search/restart-wechat", token=token, data={"id": job.id})[0], 409)
            job.phase = "waiting_wechat"
            job.downloader_pid = 999
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench, "restart_wechat_app", return_value={"ok": True, "message": "已重开"}):
                status, data = req("/api/search/restart-wechat", token=token, data={"id": job.id})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            self.assertEqual(job.wechat_notice, "已重开")

            # 已取消或下载器已退出：409 拒绝且不调用 restart_wechat_app
            with mock.patch.object(service, "pid_alive", return_value=False), \
                    mock.patch.object(workbench, "restart_wechat_app") as restart_mock:
                self.assertEqual(req("/api/search/restart-wechat", token=token, data={"id": job.id})[0], 409)
                restart_mock.assert_not_called()
            job.cancelled.set()
            with mock.patch.object(service, "pid_alive", return_value=True), \
                    mock.patch.object(workbench, "restart_wechat_app") as restart_mock:
                self.assertEqual(req("/api/search/restart-wechat", token=token, data={"id": job.id})[0], 409)
                restart_mock.assert_not_called()

    def test_p3_busy_partial_snapshot_and_structured_error_preserve_reason(self):
        job = workbench.Search("me", (["升学"], None, None, 2, "forward"))
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=True):
            job.run()
        snap = job.snapshot()
        self.assertEqual(snap["errorCode"], "downloader_busy")
        self.assertFalse(snap["networkChanged"])
        self.assertTrue(snap["nextSteps"])

        # StructuredUserError 同时保留 原因 与 建议操作；partial 快照保留原因与 nextSteps
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(workbench, "Api"), \
                mock.patch.object(radar, "probe", return_value={
                    "可用": False, "状态码": "scene19_unavailable", "说明": "搜索方式 19 被微信限流", "建议操作": "切换博主池",
                }):
            job_struct = workbench.Search("me", (["升学"], None, None, 2, "forward"))
            job_struct.run()
        snap_struct = job_struct.snapshot()
        self.assertIn("限流", snap_struct["error"])
        self.assertIn("切换博主池", snap_struct["error"])

        partial_job = workbench.Search("me", (["数学", "英语"], None, None, 5, "forward"))
        partial_job.result = {
            "模式": "选题雷达", "搜索关键词": ["数学", "英语"], "抓取时间": "2026-11-26T20:00:00",
            "作品": {"1": {
                "作品ID": "1", "发布日期": "2026-11-26", "发布时间": "2026-11-26T10:00:00",
                "博主": "模拟", "视频描述": "数学", "封面标题": "", "封面标题来源": "",
                "命中关键词": ["数学"], "话题": [], "时长秒": 10,
                "数据": {"转发": 1, "红心": 2, "点赞": 3, "评论": 4},
            }},
            "停止原因": "partial", "提醒": "搜索中途失败，已找到 1 条",
            "不完整原因": ["关键词「英语」第 1 页接口报错：超时"], "各关键词统计": [],
        }
        partial_job.network_changed = True
        partial_job.recovery = "已结束连接并核对上网设置。"
        partial_job.done.set()
        partial_snap = partial_job.snapshot()
        self.assertTrue(partial_snap["partial"])
        self.assertEqual(partial_snap["partialReasons"], ["关键词「英语」第 1 页接口报错：超时"])
        self.assertTrue(partial_snap["nextSteps"])

    def test_p4_lan_downloader_fallback_unknown_size_and_pip_phases(self):
        from wxc import setup_tools

        payload = b"fake downloader zip content"
        good_sha = hashlib.sha256(payload).hexdigest()
        called_urls = []
        progress_events = []

        class FakeResp:
            def __init__(self, body, with_length=True):
                self._buf = io.BytesIO(body)
                self.headers = {"Content-Length": str(len(body))} if with_length else {}

            def read(self, n):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

        def fake_urlopen(req, timeout=60):
            called_urls.append(req.full_url)
            if "company-mac.local" in req.full_url:
                return FakeResp(b"corrupted")
            return FakeResp(payload)

        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(setup_tools, "MIRRORS", [""]), \
                mock.patch.object(setup_tools.urllib.request, "urlopen", side_effect=fake_urlopen):
            target = Path(temp) / "dl.zip"
            setup_tools.fetch(
                "https://github.com/ltaoo/wx_channels_download/releases/download/v261123/dl.zip",
                target, good_sha, "视频号下载器",
                extra_urls=[("http://company-mac.local:8765/assets/downloader/dl.zip", "公司内网下载页", 8)],
                on_progress=progress_events.append,
            )
            self.assertEqual(target.read_bytes(), payload)
        self.assertEqual(called_urls[0], "http://company-mac.local:8765/assets/downloader/dl.zip")
        self.assertIn("github.com", called_urls[1])
        self.assertEqual(progress_events[-1]["percent"], 100)

        # 未知 Content-Length：下载途中 percent 保持 None，不假报 0%
        unknown_events = []
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(setup_tools.urllib.request, "urlopen", return_value=FakeResp(b"hello", with_length=False)):
            setup_tools._download("https://example.invalid/x.zip", Path(temp) / "x.zip", on_progress=unknown_events.append)
        self.assertIsNone(unknown_events[0]["percent"])
        self.assertIsNone(unknown_events[1]["percent"])
        self.assertEqual(unknown_events[-1]["percent"], 100)

        # install_excel 区分下载阶段与安装阶段
        excel_events = []
        fake_proc = mock.Mock()
        fake_proc.stdout = io.StringIO("Collecting openpyxl\nDownloading openpyxl.whl\nInstalling collected packages: openpyxl\n")
        fake_proc.poll.return_value = 0
        fake_proc.wait.return_value = 0
        real_import = __import__

        def block_openpyxl(name, *args, **kwargs):
            if name == "openpyxl":
                raise ImportError("missing")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=block_openpyxl), \
                mock.patch.object(setup_tools.subprocess, "Popen", return_value=fake_proc):
            setup_tools.install_excel(force=True, on_progress=excel_events.append)
        phases = [e["phase"] for e in excel_events]
        self.assertEqual(phases[0], "downloading")
        self.assertIn("installing", phases)
        self.assertLess(phases.index("downloading"), phases.index("installing"))

        # 无输出子进程在等待期间被取消时，必须在收尾时限内中断并抛出已取消
        cancel_silent = threading.Event()
        real_popen = setup_tools.subprocess.Popen

        def silent_popen(_cmd, **kwargs):
            return real_popen([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)

        stopper = threading.Timer(0.15, cancel_silent.set)
        stopper.start()
        t0 = time.monotonic()
        try:
            with mock.patch("builtins.__import__", side_effect=block_openpyxl), \
                    mock.patch.object(setup_tools.subprocess, "Popen", side_effect=silent_popen):
                with self.assertRaises(setup_tools.UserError) as exc:
                    setup_tools.install_excel(force=True, cancel=cancel_silent)
        finally:
            stopper.cancel()
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertIn("已取消", str(exc.exception))

        # 静默进程刚好返回 0 前取消，同样不得返回「已安装」
        cancel_late = threading.Event()
        wait_done = False
        silent_ok_proc = mock.Mock()
        silent_ok_proc.stdout = io.StringIO("")

        def flip_cancel_on_wait(*_args, **_kwargs):
            nonlocal wait_done
            wait_done = True
            cancel_late.set()
            return 0

        silent_ok_proc.poll.side_effect = lambda: 0 if wait_done else None
        silent_ok_proc.wait.side_effect = flip_cancel_on_wait
        with mock.patch("builtins.__import__", side_effect=block_openpyxl), \
                mock.patch.object(setup_tools, "PIP_INDEXES", [None]), \
                mock.patch.object(setup_tools.subprocess, "Popen", return_value=silent_ok_proc):
            with self.assertRaises(setup_tools.UserError) as late_exc:
                setup_tools.install_excel(force=True, cancel=cancel_late)
        self.assertIn("已取消", str(late_exc.exception))

        # 同组孙进程继承 stdout 时，取消必须终结整棵进程树且不卡关闭输出
        with tempfile.TemporaryDirectory() as pid_dir:
            gc_pid_file = Path(pid_dir) / "gc_same.pid"
            same_group_code = (
                "import pathlib, subprocess, sys, time\n"
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
                f"pathlib.Path({str(gc_pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                "time.sleep(15)\n"
            )
            cancel_tree = threading.Event()

            def spawn_same_group(_cmd, **kwargs):
                return real_popen([sys.executable, "-c", same_group_code], **kwargs)

            t_tree = threading.Timer(0.25, cancel_tree.set)
            t_tree.start()
            t0 = time.monotonic()
            try:
                with mock.patch("builtins.__import__", side_effect=block_openpyxl), \
                        mock.patch.object(setup_tools, "PIP_INDEXES", [None]), \
                        mock.patch.object(setup_tools.subprocess, "Popen", side_effect=spawn_same_group):
                    with self.assertRaises(setup_tools.UserError) as tree_exc:
                        setup_tools.install_excel(force=True, cancel=cancel_tree)
            finally:
                t_tree.cancel()
            self.assertLess(time.monotonic() - t0, 3.0)
            self.assertIn("已取消", str(tree_exc.exception))
            if gc_pid_file.is_file():
                gc_pid = int(gc_pid_file.read_text(encoding="utf-8"))
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    if not service.pid_alive(gc_pid):
                        break
                    time.sleep(0.05)
                self.assertFalse(service.pid_alive(gc_pid))

            # 脱离进程组的孙进程仍握着 stdout 写端时，取消也不得卡死在关闭输出上
            if not setup_tools.IS_WINDOWS:
                import signal as _sig

                detached_pid_file = Path(pid_dir) / "gc_detached.pid"
                detached_code = (
                    "import pathlib, subprocess, sys, time\n"
                    f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'], start_new_session=True)\n"
                    f"pathlib.Path({str(detached_pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                    "time.sleep(15)\n"
                )
                cancel_detached = threading.Event()

                def spawn_detached(_cmd, **kwargs):
                    return real_popen([sys.executable, "-c", detached_code], **kwargs)

                t_det = threading.Timer(0.25, cancel_detached.set)
                t_det.start()
                t1 = time.monotonic()
                try:
                    with mock.patch("builtins.__import__", side_effect=block_openpyxl), \
                            mock.patch.object(setup_tools, "PIP_INDEXES", [None]), \
                            mock.patch.object(setup_tools.subprocess, "Popen", side_effect=spawn_detached):
                        with self.assertRaises(setup_tools.UserError) as det_exc:
                            setup_tools.install_excel(force=True, cancel=cancel_detached)
                    self.assertLess(time.monotonic() - t1, 3.0)
                    self.assertIn("已取消", str(det_exc.exception))
                finally:
                    t_det.cancel()
                    if detached_pid_file.is_file():
                        d_pid = int(detached_pid_file.read_text(encoding="utf-8"))
                        try:
                            os.kill(d_pid, _sig.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_bundled_python_wheels_lan_route_and_self_check(self):
        from wxc import setup_tools
        from settings import FFMPEG_ASSETS, PLATFORM_ASR_WHEELS, PREBUNDLED_WHEELS, PYTHON_ASSETS, load_config

        site_mod = SiteAndToolsTests().load_site()
        config = load_config()
        with tempfile.TemporaryDirectory() as cache_dir:
            cache = Path(cache_dir)
            (cache / "python").mkdir()
            (cache / "wheels").mkdir()
            (cache / "ffmpeg").mkdir()
            (cache / "asr" / setup_tools.SENSEVOICE_MODEL_NAME).mkdir(parents=True)
            (cache / "downloader").mkdir()

            py_name, _, site_rel = PYTHON_ASSETS["mac-arm64"]
            py_tar = cache / "python" / py_name
            with tarfile.open(py_tar, "w:gz") as tf:
                info = tarfile.TarInfo("python/bin/python3.12")
                data = b"#!/bin/sh\necho py\n"
                info.size = len(data)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(data))
                safe_link = tarfile.TarInfo("python/bin/python3")
                safe_link.type = tarfile.SYMTYPE
                safe_link.linkname = "python3.12"
                tf.addfile(safe_link)
                bad_link = tarfile.TarInfo("python/bad_link")
                bad_link.type = tarfile.SYMTYPE
                bad_link.linkname = "../../../etc/passwd"
                tf.addfile(bad_link)

            for whl_name, _, _ in PREBUNDLED_WHEELS:
                with zipfile.ZipFile(cache / "wheels" / whl_name, "w") as zf:
                    mod_name = "openpyxl" if "openpyxl" in whl_name else "et_xmlfile"
                    zf.writestr(f"{mod_name}/__init__.py", "__version__ = '1.0'\n")
            for whl_name, _, _ in PLATFORM_ASR_WHEELS["mac-arm64"]:
                with zipfile.ZipFile(cache / "wheels" / whl_name, "w") as zf:
                    mod_name = "sherpa_onnx_core" if "core" in whl_name else ("sherpa_onnx" if "sherpa" in whl_name else "numpy")
                    zf.writestr(f"{mod_name}/__init__.py", "__version__ = '2.0'\n")
            ff_name, _, _ = FFMPEG_ASSETS["mac-arm64"]
            with zipfile.ZipFile(cache / "ffmpeg" / ff_name, "w") as zf:
                zf.writestr("imageio_ffmpeg/binaries/ffmpeg-osx-arm64", b"#!/bin/sh\necho ffmpeg\n")
            for fname in setup_tools.SENSEVOICE_FILES:
                (cache / "asr" / setup_tools.SENSEVOICE_MODEL_NAME / fname).write_bytes(b"model")
            (cache / "asr" / setup_tools.VAD_FILE[0]).write_bytes(b"vad")

            dl_name, _ = setup_tools.DOWNLOADER_ASSETS[("macos", "arm64")]
            (cache / "downloader" / dl_name).write_bytes(b"zip-bytes")

            pkg_bytes = site_mod.package(
                config, "mac-arm64", asset_base_url="http://company-mac.local:8765",
                cache_dir=cache, verify_checksum=False, require_bundled=True,
            )
            with zipfile.ZipFile(io.BytesIO(pkg_bytes)) as zf:
                names = zf.namelist()
                top = "视频号选题工作台助手-mac-arm64"
                self.assertEqual(zf.read(f"{top}/runtime/platform.txt").decode().strip(), "mac-arm64")
                self.assertIn(f"{top}/runtime/python/bin/python3.12", names)
                self.assertIn(f"{top}/runtime/python/bin/python3", names)
                self.assertNotIn(f"{top}/runtime/python/bad_link", names)
                self.assertIn(f"{top}/runtime/python/{site_rel}/openpyxl/__init__.py", names)
                cfg = json.loads(zf.read(f"{top}/维护用/源码/helper/config.json"))
                self.assertEqual(cfg["asset_base_url"], "http://company-mac.local:8765")

            # 验证 verify_extracted_python 通过/失败行为（含 asr-manifest.json 时必须自检 sherpa_onnx 与 numpy）
            with mock.patch.object(site_mod.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as py_chk:
                site_mod.verify_extracted_python(pkg_bytes, "mac-arm64")
            self.assertIn("import ssl, openpyxl, sherpa_onnx, numpy", py_chk.call_args.args[0])
            with mock.patch.object(site_mod.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="", stderr="No module")):
                with self.assertRaises(RuntimeError):
                    site_mod.verify_extracted_python(pkg_bytes, "mac-arm64")

            # 缺第二个 wheel 时，create_site 拒绝提供不完整的包并标为「待准备」
            (cache / "wheels" / PREBUNDLED_WHEELS[1][0]).unlink()
            with mock.patch.object(site_mod, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                partial_listener = site_mod.create_site(config, "http://company-mac.local:8765", "127.0.0.1",
                                                        cache_dir=cache, verify_checksum=False)
            self.assertNotIn("/packages/workbench-mac-arm64.zip", partial_listener.packages)
            self.assertIn("待准备", partial_listener.download_page.decode("utf-8"))

    def test_multi_keyword_page1_error_isolation_dedup_merge_and_abort(self):
        # 1. 3 个词：第 2 词首页报错，第 3 词首页照样执行，且同一作品在不同结果里有不同描述时保留全部命中词！
        from wxc.util import resolve_range

        progress_seen = []
        p_kw1 = page([
            fake_entry(101, description="数学学习", forward=900),
            fake_entry(999, description="数学方法合集", forward=200),
        ], "m1")
        p_kw2_err = {"wxc_shim": 1, "errCode": 10, "errMsg": "单词接口超时"}
        p_kw3 = page([
            fake_entry(999, description="奥数避坑合集", forward=200),
            fake_entry(104, description="数学学习 · 英语启蒙", title="奥数避坑", forward=50),
            fake_entry(105, description="纯封面标题不算", forward=9999),
        ])

        start, end = resolve_range(days=30)
        api = mock.Mock()
        api.search_raw.side_effect = [p_kw1, p_kw2_err, p_kw3]
        pause = mock.Mock()
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            data = radar.search_videos(
                ["数学", "英语", "奥数"], start, end, None,
                api=api, checkpoint=pause, max_results=2, on_progress=progress_seen.append,
            )

        self.assertEqual(api.search_raw.call_count, 3)
        self.assertEqual(data["停止原因"], "partial")
        self.assertEqual(list(data["作品"]), ["104", "999"])
        self.assertEqual(data["作品"]["999"]["命中关键词"], ["数学", "奥数"])
        self.assertEqual(data["各关键词统计"][1]["说明"], "第 1 页接口报错：单词接口超时")
        self.assertNotIn("105", data["作品"])
        self.assertTrue(any(p["keywordIndex"] == 3 and p["page"] == 1 for p in progress_seen))

        # 2. 全局脚本失效（wxc_shim != 1）时立即中止后续词，并标明后续词「未执行（已中止）」
        api_fatal = mock.Mock()
        api_fatal.search_raw.side_effect = [
            page([fake_entry(101, description="数学学习", forward=10)]),
            {"errCode": 0, "data": {"objectList": []}},  # 缺 wxc_shim -> fatal
            page([fake_entry(102, description="奥数", forward=10)]),
        ]
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            aborted = radar.search_videos(
                ["数学", "英语", "奥数"], start, end, None,
                api=api_fatal, checkpoint=mock.Mock(), max_results=5,
            )
        self.assertEqual(api_fatal.search_raw.call_count, 2)
        self.assertEqual(aborted["停止原因"], "partial")
        self.assertEqual(aborted["各关键词统计"][2]["说明"], "未执行（已中止）")

        # 3. 支持满额 20 个不同关键词同时搜索并正常统计
        twenty_kws = [f"词{i:02d}" for i in range(1, 21)]
        api_20 = mock.Mock()
        api_20.search_raw.side_effect = [page([fake_entry(2000 + i, description=f"词{i:02d}")]) for i in range(1, 21)]
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            res_20 = radar.search_videos(twenty_kws, start, end, None, api=api_20, checkpoint=mock.Mock(), max_results=20)
        self.assertEqual(len(res_20["作品"]), 20)
        self.assertEqual(res_20["翻页数"], 20)

        # 4. 拼接后的展示文字（如 "数学 / 英语"）绝不反向触发额外关键词命中
        api_join = mock.Mock()
        api_join.search_raw.side_effect = [
            page([fake_entry(777, description="数学方法")]),
            page([fake_entry(777, description="英语提分")]),
            page([]),
        ]
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            res_join = radar.search_videos(
                ["数学", "英语", "数学 / 英语"], start, end, None,
                api=api_join, checkpoint=mock.Mock(), max_results=5,
            )
        joined_work = res_join["作品"]["777"]
        self.assertEqual(joined_work["命中关键词"], ["数学", "英语"])
        self.assertNotIn("数学 / 英语", joined_work["命中关键词"])

    def test_old_backup_failure_before_start_persists_recovery_failed_without_stopping_other_task(self):
        with tempfile.TemporaryDirectory() as rt_dir, tempfile.TemporaryDirectory() as state_dir:
            rt = Path(rt_dir)
            svc_file = rt / "service.json"
            bak_file = rt / "network-backup.json"
            orig_svc = '{"pid": 5555, "下载器": "/other/wx_video_download"}'
            svc_file.write_text(orig_svc, encoding="utf-8")
            bak_file.write_text('{"状态": "待恢复", "设置": {"后端": "macos", "服务": {}}}', encoding="utf-8")

            app = workbench.Workbench(state_dir, confirm=mock.Mock(return_value=True))
            with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                    mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                    mock.patch.object(service, "port_open", return_value=False), \
                    mock.patch.object(service.Api, "alive", return_value=False), \
                    mock.patch.object(service, "find_tool", return_value=(Path("/fake/dl"), "test")), \
                    mock.patch.object(service, "inspect_downloader", return_value={"匹配": True, "提示": []}), \
                    mock.patch.object(service, "restore_network", return_value={"需要恢复": True, "已恢复并核对一致": False}), \
                    mock.patch.object(service, "stop_verified") as stop_mock:
                job = workbench.Search(
                    "me", (["升学"], None, None, 2, "forward"),
                    on_recovery_status=app.record_recovery_status,
                )
                job.run()

            snap = job.snapshot()
            stop_mock.assert_not_called()
            self.assertTrue(snap["networkChanged"])
            self.assertEqual(snap["errorCode"], "recovery_failed")
            self.assertIn("旧备份恢复未核对", snap["recovery"])
            self.assertIn("旧备份恢复未核对", snap["error"])
            self.assertEqual(svc_file.read_text(encoding="utf-8"), orig_svc)

            with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                    mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
                status_report = app.status("me")
            self.assertIn("旧备份恢复未核对", status_report["recoveryWarning"])

            # 恢复旧备份时中途系统命令抛错（如第一项已改、第二项被拒），同样走结构化告警并保留原始报错原因
            with tempfile.TemporaryDirectory() as state_dir_err:
                app_err = workbench.Workbench(state_dir_err, confirm=mock.Mock(return_value=True))
                with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                        mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                        mock.patch.object(service, "port_open", return_value=False), \
                        mock.patch.object(service.Api, "alive", return_value=False), \
                        mock.patch.object(service, "find_tool", return_value=(Path("/fake/dl"), "test")), \
                        mock.patch.object(service, "inspect_downloader", return_value={"匹配": True, "提示": []}), \
                        mock.patch.object(service, "restore_network", side_effect=service.UserError("命令失败：networksetup 权限被拒绝")), \
                        mock.patch.object(service, "stop_verified") as stop_err_mock:
                    job_err = workbench.Search(
                        "me", (["升学"], None, None, 2, "forward"),
                        on_recovery_status=app_err.record_recovery_status,
                    )
                    job_err.run()
                snap_err = job_err.snapshot()
                stop_err_mock.assert_not_called()
                self.assertTrue(snap_err["networkChanged"])
                self.assertEqual(snap_err["errorCode"], "recovery_failed")
                self.assertIn("旧备份恢复未核对", snap_err["recovery"])
                self.assertIn("networksetup 权限被拒绝", snap_err["error"])
                self.assertEqual(svc_file.read_text(encoding="utf-8"), orig_svc)
                with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                        mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
                    self.assertIn("旧备份恢复未核对", app_err.status("me")["recoveryWarning"])

            # 无待恢复备份但清理残余采集代理时系统命令抛错，同样保存告警且不调用通用停止函数
            bak_file.unlink()
            with tempfile.TemporaryDirectory() as state_dir_turn:
                app_turn = workbench.Workbench(state_dir_turn, confirm=mock.Mock(return_value=True))
                with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                        mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                        mock.patch.object(service, "port_open", return_value=False), \
                        mock.patch.object(service.Api, "alive", return_value=False), \
                        mock.patch.object(service, "find_tool", return_value=(Path("/fake/dl"), "test")), \
                        mock.patch.object(service, "inspect_downloader", return_value={"匹配": True, "提示": []}), \
                        mock.patch.object(service.network, "snapshot", return_value={"后端": "macos", "服务": {}}), \
                        mock.patch.object(service.network, "points_to_us", return_value=True), \
                        mock.patch.object(service.network, "turn_off_ours", side_effect=service.UserError("命令失败：关闭代理被拒")), \
                        mock.patch.object(service, "stop_verified") as stop_turn_mock:
                    job_turn = workbench.Search(
                        "me", (["升学"], None, None, 2, "forward"),
                        on_recovery_status=app_turn.record_recovery_status,
                    )
                    job_turn.run()
                snap_turn = job_turn.snapshot()
                stop_turn_mock.assert_not_called()
                self.assertTrue(snap_turn["networkChanged"])
                self.assertEqual(snap_turn["errorCode"], "recovery_failed")
                self.assertIn("旧备份恢复未核对", snap_turn["recovery"])
                self.assertIn("关闭代理被拒", snap_turn["error"])
                with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                        mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
                    self.assertIn("旧备份恢复未核对", app_turn.status("me")["recoveryWarning"])

    def test_real_service_start_port_conflict_before_backup_leaves_other_tool_alone(self):
        with tempfile.TemporaryDirectory() as rt_dir:
            rt = Path(rt_dir)
            svc_file = rt / "service.json"
            bak_file = rt / "network-backup.json"
            orig_svc = '{"pid": 9876, "下载器": "/other/wx_video_download"}'
            orig_bak = '{"状态": "待恢复", "设置": {}}'
            svc_file.write_text(orig_svc, encoding="utf-8")
            bak_file.write_text(orig_bak, encoding="utf-8")

            port_calls = 0

            def fake_port_open(_port):
                nonlocal port_calls
                port_calls += 1
                return port_calls > 2

            with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": rt_dir}), \
                    mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                    mock.patch.object(service, "port_open", side_effect=fake_port_open), \
                    mock.patch.object(service.Api, "alive", return_value=False), \
                    mock.patch.object(service, "stop_verified") as stop_mock:
                job = workbench.Search("me", (["升学"], None, None, 2, "forward"))
                job.run()

            snap = job.snapshot()
            self.assertFalse(snap["networkChanged"])
            self.assertEqual(snap["errorCode"], "downloader_busy")
            stop_mock.assert_not_called()
            self.assertEqual(svc_file.read_text(encoding="utf-8"), orig_svc)
            self.assertEqual(bak_file.read_text(encoding="utf-8"), orig_bak)


class C2BaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.state_dir = self.root / "workbench-state"
        self.mat_dir = self.root / "materials"
        self.confirm = mock.Mock(return_value=True)

    def _make_app(self, **kwargs):
        return workbench.Workbench(
            self.state_dir,
            confirm=self.confirm,
            default_material_root=self.mat_dir,
            **kwargs,
        )

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def req(path, token="", data=None, method=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{method or ('POST' if data is not None else 'GET')} {path} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp

        self.assertEqual(req("/api/pair/request", data={})[0], 200)
        code = self.confirm.call_args.args[1]
        token = req("/api/pair", data={"code": code})[1]["token"]
        return req, token

    def test_export_does_not_materialize_and_first_materialize_is_skill_compatible(self):
        from wxc import report

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = workbench.Search(owner, (["广州小升初"], None, None, 2, "forward"))
        job.result = {
            "模式": "选题雷达",
            "搜索关键词": ["广州小升初"],
            "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）",
            "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00",
            "各关键词统计": [{"关键词": "广州小升初", "翻页数": 1, "扫描视频数": 2, "日期范围内": 2}],
            "提醒": "已找到 2 条，达到设定条数",
            "作品": {
                "w1": {
                    "作品ID": "w1",
                    "发布时间": "2026-11-20T18:00:00+08:00",
                    "发布日期": "2026-11-20",
                    "博主": "悦姐探粤校",
                    "博主username": "v2_yue@finder",
                    "封面标题": "期中作文题曝光",
                    "封面标题来源": "平台短标题",
                    "视频描述": "越秀期中作文",
                    "时长秒": 65,
                    "数据": {"点赞": 100, "评论": 12, "转发": 240, "红心": 88, "抓取时间": "2026-11-27T12:00:00+08:00"},
                    "命中关键词": ["广州小升初"],
                    "exportId": "eid1",
                    "objectNonceId": "nid1",
                    "url": "https://secret.example/video.mp4?token=abc",
                    "decodeKey": "secret-decode-key",
                    "api_key": "sk-never-save",
                }
            },
        }
        job.done.set()
        app.jobs[job.id] = job

        # 只导出 Excel 时不落盘雷达目录
        status, xlsx_bytes = req("/api/export", token=token, data={"id": job.id, "ids": ["w1"], "sort": "forward"})
        self.assertEqual(status, 200)
        self.assertTrue(xlsx_bytes.startswith(b"PK"))
        self.assertFalse(self.mat_dir.exists())

        # 首次下载/出稿落盘
        folder = app.ensure_job_materialized(owner, job.id)
        self.assertTrue(folder.is_dir())
        self.assertTrue((folder / "雷达结果.json").is_file())
        self.assertTrue((folder / "素材清单.json").is_file())
        radar_text = (folder / "雷达结果.json").read_text(encoding="utf-8")
        manifest_text = (folder / "素材清单.json").read_text(encoding="utf-8")
        for text in (radar_text, manifest_text):
            for secret in ("secret.example", "token=abc", "secret-decode-key", "sk-never-save"):
                self.assertNotIn(secret, text)

        # 技能 report.status 与 radar.download_plan 都能识别该目录
        st = report.status(folder)
        self.assertEqual(st["作品数"], 1)
        fake_entry = {
            "id": "w1",
            "createtime": 1795082400,
            "contact": {"username": "v2_yue@finder", "nickname": "悦姐探粤校"},
            "objectDesc": {
                "description": "越秀期中作文",
                "media": [{"url": "https://tmp.example/v", "urlToken": "tok", "videoPlayLen": 65,
                           "spec": [{"fileFormat": "xWT111", "width": 720, "height": 1280, "fileSize": 1024000}]}],
            },
        }
        fake_api = SimpleNamespace(
            require_channels=lambda: None,
            list_tasks=lambda: [],
            fetch_feed_profile=lambda **_kw: fake_entry,
        )
        _todo, _rdata, plan = radar.download_plan(folder, ids="w1", api=fake_api)
        self.assertEqual(plan["要下载"], 1)

        # 已有文稿与用户自建表不被覆盖，重复落盘复用同目录
        sub = folder / radar.radar_folder_name(job.result["作品"]["w1"])
        sub.mkdir(parents=True, exist_ok=True)
        draft = sub / "脚本文案.txt"
        draft.write_text("人工改好的文稿", encoding="utf-8")
        user_book = folder / "我的手写表.xlsx"
        user_book.write_bytes(b"user-excel")
        self.assertEqual(app.ensure_job_materialized(owner, job.id), folder)
        self.assertEqual(draft.read_text(encoding="utf-8"), "人工改好的文稿")
        self.assertEqual(user_book.read_bytes(), b"user-excel")

    def test_task_store_atomic_locked_scrubbed_and_relative_paths(self):
        import storage

        store = storage.TaskStore(self.mat_dir)
        saved = store.upsert("w1", {
            "雷达文件夹": "选题雷达-小升初-20261127",
            "步骤": "downloading",
            "失败原因": (
                "请求 https://video.example.com/a?urltoken=xyz&sign=secret 失败；"
                "Authorization: Bearer jwt.secret.token api_key=my_api_key_999 sk-deepseek1234567890"
            ),
            "api_key": "sk-leak",
            "token": "tok-leak",
            "结果文件": {"原始识别稿": "选题雷达-小升初-20261127/11.20-博主-标题/原始识别稿.txt"},
        })
        self.assertEqual(saved["步骤"], "downloading")
        raw_text = store.file_path.read_text(encoding="utf-8")
        for secret in (
            "video.example.com", "urltoken", "xyz", "sk-leak", "tok-leak",
            "jwt.secret.token", "my_api_key_999", "sk-deepseek1234567890",
        ):
            self.assertNotIn(secret, raw_text)
        self.assertEqual(
            saved["结果文件"]["原始识别稿"],
            "选题雷达-小升初-20261127/11.20-博主-标题/原始识别稿.txt",
        )
        app = self._make_app()
        listed = app.list_tasks("owner")
        self.assertEqual(listed["tasks"][0]["step"], "interrupted")
        self.assertEqual(store.get("w1", radar_folder="选题雷达-小升初-20261127")["步骤"], "downloading")
        self.assertEqual(store.file_path.read_text(encoding="utf-8"), raw_text)

    def test_path_boundaries_and_material_dir_validation(self):
        import storage

        self.mat_dir.mkdir(parents=True, exist_ok=True)
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        escape_link = self.mat_dir / "escape.txt"
        escape_link.symlink_to(outside)

        for bad in ("../outside.txt", "/etc/passwd", "escape.txt", "", "a/../../outside.txt"):
            with self.subTest(bad=bad):
                with self.assertRaises(workbench.UserError):
                    storage.resolve_material_path(self.mat_dir, bad)

        good_file = self.mat_dir / "ok" / "note.txt"
        good_file.parent.mkdir(parents=True, exist_ok=True)
        good_file.write_text("ok", encoding="utf-8")
        self.assertEqual(storage.resolve_material_path(self.mat_dir, "ok/note.txt"), good_file.resolve())

        app = self._make_app()
        req, token = self._pair(app)
        for bad_dir in ("/", str(Path.home()), ""):
            self.assertEqual(req("/api/material-dir", token=token, data={"path": bad_dir})[0], 400)
        custom_dir = self.root / "custom-materials"
        status, res = req("/api/material-dir", token=token, data={"path": str(custom_dir)})
        self.assertEqual(status, 200)
        self.assertEqual(res["materialDir"], str(custom_dir.resolve()))
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
            st_status, st_body = req("/api/status", token=token)
            self.assertEqual(st_status, 200)
            self.assertEqual(st_body["materialDir"], str(custom_dir.resolve()))
            self.assertTrue(st_body["materialDirAnnounced"])

    def test_version_check_prompt_and_offline_fallback(self):
        from settings import PAGE_FILE, ROOT

        app_old = self._make_app(
            package_version="C1.1-20261126-1",
            asset_base_url=COMPANY,
            version_fetcher=lambda _url: {"package_version": "C2-20261127-1", "download_url": COMPANY},
        )
        req, token = self._pair(app_old)
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
            st, body = req("/api/status", token=token)
        self.assertEqual(st, 200)
        self.assertTrue(body["versionInfo"]["hasUpdate"])
        self.assertEqual(body["versionInfo"]["downloadUrl"], COMPANY)

        app_same = self._make_app(
            package_version="C2-20261127-1",
            asset_base_url=COMPANY,
            version_fetcher=lambda _url: {"package_version": "C2-20261127-1", "download_url": COMPANY},
        )
        self.assertFalse(app_same.version_info()["hasUpdate"])

        def fail_fetch(_url):
            raise TimeoutError("offline")

        app_offline = self._make_app(
            package_version="C2-20261127-1",
            asset_base_url=COMPANY,
            version_fetcher=fail_fetch,
        )
        req_off, token_off = self._pair(app_offline)
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
            st_off, body_off = req_off("/api/status", token=token_off)
        self.assertEqual(st_off, 200)
        self.assertFalse(body_off["versionInfo"]["hasUpdate"])

        html = (ROOT / "工作台原型" / PAGE_FILE).read_text(encoding="utf-8")
        self.assertIn("update-banner-link", html)
        self.assertIn("有新版本，去下载页更新", html)

    def test_package_upgrade_preserves_runtime_workbench_and_material_dirs(self):
        import storage

        rt_dir = self.root / "wx-runtime"
        (rt_dir / "certs").mkdir(parents=True, exist_ok=True)
        (rt_dir / "certs" / "channels-local-ca.pem").write_text("cert", encoding="utf-8")
        (rt_dir / "network-backup.json").write_text('{"状态": "已恢复"}', encoding="utf-8")

        app_v1 = self._make_app(package_version="C1.1-20261126-1")
        _req1, token = self._pair(app_v1)
        app_v1.mark_wechat_connected()
        app_v1.set_material_dir(str(self.mat_dir))
        store = storage.TaskStore(self.mat_dir)
        store.upsert("w1", {"步骤": "done", "雷达文件夹": "选题雷达-测试-20261127"})
        pool_file = self.mat_dir / ".工作台" / "博主池.json"
        pool_file.write_text('{"博主": [{"username": "v2_a@finder"}]}', encoding="utf-8")

        # 模拟替换为新版本启动包目录，仅保留 ~/.wx-channels、~/.wxc-workbench 和素材目录
        app_v2 = self._make_app(package_version="C2-20261127-1")
        listener = SimpleNamespace(app=app_v2, host_header="127.0.0.1:8766", local_address=LOCAL)
        fields = {
            "Host": listener.host_header, "X-WXC-Workbench": "1",
            "Origin": LOCAL, "Authorization": "Bearer " + token,
        }
        raw = "GET /api/status HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n"
        sock = MemoryConnection(raw.encode())
        with mock.patch.dict(os.environ, {"WX_CHANNELS_RUNTIME": str(rt_dir)}), \
                mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
            server.Handler(sock, ("127.0.0.1", 1234), listener)
        meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
        self.assertEqual(int(meta.split()[1]), 200)
        body = json.loads(resp)
        self.assertTrue(body["wechatConnectedEver"])
        self.assertEqual(body["materialDir"], str(self.mat_dir.resolve()))
        self.assertEqual(body["packageVersion"], "C2-20261127-1")
        self.assertTrue((rt_dir / "certs" / "channels-local-ca.pem").is_file())
        self.assertTrue((rt_dir / "network-backup.json").is_file())
        self.assertEqual(storage.TaskStore(self.mat_dir).get("w1")["步骤"], "done")
        self.assertTrue(pool_file.is_file())

    def test_extracted_package_starts_helper_in_clean_subprocess(self):
        from settings import ROOT, load_config

        spec = importlib.util.spec_from_file_location("wxc_site_pkg_start", HELPER / "site.py")
        site_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(site_mod)

        config = load_config()
        with tempfile.TemporaryDirectory() as empty_cache, tempfile.TemporaryDirectory() as unpack_dir:
            pkg_bytes = site_mod.package(config, "mac-arm64", cache_dir=empty_cache)
            with zipfile.ZipFile(io.BytesIO(pkg_bytes)) as zf:
                zf.extractall(unpack_dir)
            top = Path(unpack_dir) / "视频号选题工作台助手-mac-arm64"
            helper_server = top / "维护用" / "源码" / "helper" / "server.py"
            clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            clean_env["WX_CHANNELS_RUNTIME"] = str(self.root / "clean-rt")
            res = subprocess.run(
                [sys.executable, str(helper_server), "--check-env"],
                cwd=unpack_dir, env=clean_env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            parsed = json.loads(res.stdout)
            self.assertIn("当前已指向采集代理", parsed)

            # 同时验证在干净 cwd 与无 PYTHONPATH 下能直接 import workbench 与 storage 并启动本地服务校验
            res_import = subprocess.run(
                [sys.executable, "-c",
                 "import sys; sys.path.insert(0, sys.argv[1]); import server, workbench, storage; "
                 "app = workbench.Workbench(sys.argv[2], default_material_root=sys.argv[3]); "
                 "assert app.package_version == sys.argv[4]",
                 str(top / "维护用" / "源码" / "helper"),
                 str(self.root / "clean-wb"),
                 str(self.root / "clean-mat"),
                 config["package_version"]],
                cwd=unpack_dir, env=clean_env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(res_import.returncode, 0, res_import.stderr)

    def test_concurrent_materialize_and_partial_write_retry_reuse_folder(self):
        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = workbench.Search(owner, (["并发"], None, None, 2, "forward"))
        job.result = {
            "模式": "选题雷达",
            "搜索关键词": ["并发"],
            "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）",
            "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00",
            "各关键词统计": [],
            "提醒": "",
            "作品": {
                "w1": {
                    "作品ID": "w1",
                    "发布时间": "2026-11-20T18:00:00+08:00",
                    "发布日期": "2026-11-20",
                    "博主": "悦姐",
                    "封面标题": "测试并发",
                    "封面标题来源": "平台短标题",
                    "视频描述": "测试",
                    "时长秒": 30,
                    "数据": {"点赞": 1, "评论": 1, "转发": 2, "红心": 1, "抓取时间": "2026-11-27T12:00:00+08:00"},
                    "命中关键词": ["并发"],
                }
            },
        }
        job.done.set()
        app.jobs[job.id] = job

        # 1. 两线程同时落盘同一个 job，只生成一个雷达目录
        barrier = threading.Barrier(2)
        results = []

        def worker():
            barrier.wait()
            results.append(app.ensure_job_materialized(owner, job.id))

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(list(self.mat_dir.iterdir())), 1)

        # 2. 写第二份 JSON 失败后重试，仍复用原目录，不留第二个半成品目录
        job2 = workbench.Search(owner, (["重试"], None, None, 2, "forward"))
        job2.result = {**job.result, "搜索关键词": ["重试"]}
        job2.done.set()
        app.jobs[job2.id] = job2

        real_write_json = radar.atomic_write_json
        fail_once = {"done": False}

        def flaky_write(path, data):
            if Path(path).name == radar.RADAR_RESULT_NAME and not fail_once["done"]:
                fail_once["done"] = True
                raise OSError("disk full")
            return real_write_json(path, data)

        with mock.patch.object(radar, "atomic_write_json", side_effect=flaky_write):
            with self.assertRaises(OSError):
                app.ensure_job_materialized(owner, job2.id)
        first_chosen = Path(job2.radar_folder)
        self.assertTrue((first_chosen / "素材清单.json").is_file())
        self.assertFalse((first_chosen / "雷达结果.json").exists())

        retried = app.ensure_job_materialized(owner, job2.id)
        self.assertEqual(retried, first_chosen)
        self.assertTrue((retried / "雷达结果.json").is_file())
        self.assertEqual(len(list(self.mat_dir.iterdir())), 2)

        # 3. 切换素材目录后，旧搜索应落盘到新的素材目录而非旧缓存目录
        new_mat = self.root / "new-materials"
        self.assertEqual(req("/api/material-dir", token=token, data={"path": str(new_mat)})[0], 200)
        moved = app.ensure_job_materialized(owner, job.id)
        self.assertTrue(moved.is_relative_to(new_mat.resolve()))
        self.assertTrue((moved / "雷达结果.json").is_file())

    def test_same_video_across_batches_isolated_and_symlink_meta_rejected(self):
        import storage

        store = storage.TaskStore(self.mat_dir)
        store.upsert("w1", {
            "步骤": "done",
            "结果文件": {"脚本文案": "选题雷达-A-20261127/11.20-博主-标题/脚本文案.txt"},
        }, radar_folder="选题雷达-A-20261127")
        store.upsert("w1", {
            "步骤": "queued",
        }, radar_folder="选题雷达-B-20261127")

        task_a = store.get("w1", radar_folder="选题雷达-A-20261127")
        task_b = store.get("w1", radar_folder="选题雷达-B-20261127")
        self.assertEqual(task_a["步骤"], "done")
        self.assertEqual(task_a["结果文件"]["脚本文案"], "选题雷达-A-20261127/11.20-博主-标题/脚本文案.txt")
        self.assertEqual(task_b["步骤"], "queued")
        self.assertNotIn("结果文件", task_b)
        self.assertEqual(len(store.find_by_work_id("w1")), 2)

        # 不允许把 A 批的文稿路径写入 B 批任务
        with self.assertRaises(workbench.UserError):
            store.upsert("w1", {
                "步骤": "done",
                "结果文件": {"脚本文案": "选题雷达-A-20261127/11.20-博主-标题/脚本文案.txt"},
            }, radar_folder="选题雷达-B-20261127")

        # .工作台 指向外部符号链接时直接拒绝，不得写入外部目录
        outside_meta = self.root / "outside-meta"
        outside_meta.mkdir(parents=True, exist_ok=True)
        bad_mat = self.root / "bad-mat"
        bad_mat.mkdir(parents=True, exist_ok=True)
        (bad_mat / ".工作台").symlink_to(outside_meta)
        bad_store = storage.TaskStore(bad_mat)
        with self.assertRaises(workbench.UserError):
            bad_store.upsert("w1", {"步骤": "queued"}, radar_folder="选题雷达-A")
        self.assertEqual(list(outside_meta.iterdir()), [])

    def test_async_slow_version_check_completes_via_version_check_endpoint(self):
        gate = threading.Event()

        def slow_fetch(_url):
            gate.wait(timeout=3)
            return {"package_version": "C2-20261127-2", "download_url": COMPANY}

        app = self._make_app(
            package_version="C2-20261127-1",
            asset_base_url=COMPANY,
            version_fetcher=slow_fetch,
            async_version_check=True,
        )
        req, token = self._pair(app)
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "notice": ""}):
            st, body = req("/api/status", token=token)
        self.assertEqual(st, 200)
        self.assertTrue(body["versionInfo"]["checking"])
        self.assertFalse(body["versionInfo"]["hasUpdate"])

        gate.set()
        deadline = time.monotonic() + 2
        latest = None
        while time.monotonic() < deadline:
            st_chk, latest = req("/api/version-check", token=token)
            self.assertEqual(st_chk, 200)
            if not latest.get("checking"):
                break
            time.sleep(0.02)
        self.assertIsNotNone(latest)
        self.assertFalse(latest["checking"])
        self.assertTrue(latest["hasUpdate"])
        self.assertEqual(latest["downloadUrl"], COMPANY)

    def test_two_concurrent_same_keyword_batches_claim_distinct_folders(self):
        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)

        def make_job(wid):
            j = workbench.Search(owner, (["同词并发"], None, None, 2, "forward"))
            j.result = {
                "模式": "选题雷达",
                "搜索关键词": ["同词并发"],
                "来源": "关键词搜视频（搜索方式 19）",
                "范围": "2026-11-01 至 2026-11-27（首尾都含）",
                "主排序": "forward",
                "抓取时间": "2026-11-27T12:00:00+08:00",
                "各关键词统计": [],
                "提醒": "",
                "作品": {
                    wid: {
                        "作品ID": wid,
                        "发布时间": "2026-11-20T18:00:00+08:00",
                        "发布日期": "2026-11-20",
                        "博主": f"博主{wid}",
                        "封面标题": f"标题{wid}",
                        "封面标题来源": "平台短标题",
                        "视频描述": f"描述{wid}",
                        "时长秒": 30,
                        "数据": {"点赞": 1, "评论": 1, "转发": 2, "红心": 1, "抓取时间": "2026-11-27T12:00:00+08:00"},
                        "命中关键词": ["同词并发"],
                    }
                },
            }
            j.done.set()
            app.jobs[j.id] = j
            return j

        job_a = make_job("wA")
        job_b = make_job("wB")
        barrier = threading.Barrier(2)
        chosen = {}

        def worker(job_id, key):
            barrier.wait()
            chosen[key] = app.ensure_job_materialized(owner, job_id)

        t1 = threading.Thread(target=worker, args=(job_a.id, "A"))
        t2 = threading.Thread(target=worker, args=(job_b.id, "B"))
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertNotEqual(chosen["A"], chosen["B"])
        self.assertEqual(set((json.loads((chosen["A"] / "雷达结果.json").read_text(encoding="utf-8"))["作品"]).keys()), {"wA"})
        self.assertEqual(set((json.loads((chosen["B"] / "雷达结果.json").read_text(encoding="utf-8"))["作品"]).keys()), {"wB"})
        self.assertEqual(set((json.loads((chosen["A"] / "素材清单.json").read_text(encoding="utf-8"))["作品"]).keys()), {"wA"})
        self.assertEqual(set((json.loads((chosen["B"] / "素材清单.json").read_text(encoding="utf-8"))["作品"]).keys()), {"wB"})

    def test_material_dir_switch_mid_save_keeps_single_root_for_job_and_task(self):
        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = workbench.Search(owner, (["切换目录"], None, None, 2, "forward"))
        job.result = {
            "模式": "选题雷达",
            "搜索关键词": ["切换目录"],
            "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）",
            "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00",
            "各关键词统计": [],
            "提醒": "",
            "作品": {
                "w1": {
                    "作品ID": "w1",
                    "发布时间": "2026-11-20T18:00:00+08:00",
                    "发布日期": "2026-11-20",
                    "博主": "悦姐",
                    "封面标题": "测试",
                    "封面标题来源": "平台短标题",
                    "视频描述": "测试",
                    "时长秒": 30,
                    "数据": {"点赞": 1, "评论": 1, "转发": 2, "红心": 1, "抓取时间": "2026-11-27T12:00:00+08:00"},
                    "命中关键词": ["切换目录"],
                }
            },
        }
        job.done.set()
        app.jobs[job.id] = job

        switched_root = self.root / "switched-materials"
        real_materialize = radar.materialize_radar_folder

        def switch_during_materialize(*args, **kwargs):
            req("/api/material-dir", token=token, data={"path": str(switched_root)})
            return real_materialize(*args, **kwargs)

        with mock.patch.object(radar, "materialize_radar_folder", side_effect=switch_during_materialize):
            ctx = app.prepare_job_context(owner, job.id)

        self.assertEqual(ctx["material_root"], self.mat_dir.resolve())
        self.assertTrue(ctx["radar_folder"].is_relative_to(ctx["material_root"]))
        saved = ctx["task_store"].upsert("w1", {
            "步骤": "done",
            "结果文件": {"原始识别稿": f"{ctx['rel_folder']}/11.20-悦姐-测试/原始识别稿.txt"},
        }, radar_folder=ctx["rel_folder"])
        self.assertEqual(saved["所属雷达文件夹"], ctx["rel_folder"])
        self.assertEqual(ctx["task_store"].material_root, self.mat_dir.resolve())

    def test_task_store_whitelist_drops_nested_secrets_and_unknown_fields(self):
        import storage

        store = storage.TaskStore(self.mat_dir)
        saved = store.upsert("w1", {
            "步骤": "failed",
            "失败步骤": "polishing",
            "未知字段": {"extra": "should-drop"},
            "诊断": {
                "错误码": "insufficient_balance",
                "提示": "余额不足，请求 sk-nestsecret123456 失败",
                "deepseek_key": "sk-secret-ds",
                "access_token": "tok-access-secret",
                "x-api-key": "x-secret-key",
                "nested": {"authorization": "Bearer abcdefghij"},
            },
        }, radar_folder="选题雷达-白名单-20261127")

        raw_text = store.file_path.read_text(encoding="utf-8")
        for forbidden in (
            "未知字段", "should-drop", "诊断", "deepseek_key", "sk-secret-ds",
            "access_token", "tok-access-secret", "x-api-key", "x-secret-key",
            "sk-nestsecret123456", "abcdefghij",
        ):
            self.assertNotIn(forbidden, raw_text)
        self.assertEqual(saved["错误码"], "insufficient_balance")
        self.assertIn("余额不足", saved["失败原因"])

    def test_switch_back_to_original_material_dir_reuses_original_folder(self):
        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = workbench.Search(owner, (["往返切换"], None, None, 2, "forward"))
        job.result = {
            "模式": "选题雷达",
            "搜索关键词": ["往返切换"],
            "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）",
            "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00",
            "各关键词统计": [],
            "提醒": "",
            "作品": {
                "w1": {
                    "作品ID": "w1",
                    "发布时间": "2026-11-20T18:00:00+08:00",
                    "发布日期": "2026-11-20",
                    "博主": "悦姐",
                    "封面标题": "测试往返",
                    "封面标题来源": "平台短标题",
                    "视频描述": "测试",
                    "时长秒": 30,
                    "数据": {"点赞": 1, "评论": 1, "转发": 2, "红心": 1, "抓取时间": "2026-11-27T12:00:00+08:00"},
                    "命中关键词": ["往返切换"],
                }
            },
        }
        job.done.set()
        app.jobs[job.id] = job

        dir_a = self.mat_dir
        dir_b = self.root / "materials-B"
        folder_a1 = app.ensure_job_materialized(owner, job.id)
        self.assertTrue(folder_a1.is_relative_to(dir_a.resolve()))

        self.assertEqual(req("/api/material-dir", token=token, data={"path": str(dir_b)})[0], 200)
        folder_b = app.ensure_job_materialized(owner, job.id)
        self.assertTrue(folder_b.is_relative_to(dir_b.resolve()))

        self.assertEqual(req("/api/material-dir", token=token, data={"path": str(dir_a)})[0], 200)
        folder_a2 = app.ensure_job_materialized(owner, job.id)
        self.assertEqual(folder_a2, folder_a1)
        self.assertEqual(len(list(dir_a.iterdir())), 1)

    def test_task_store_type_validation_and_corrupted_entry_does_not_block_recovery(self):
        import storage

        store = storage.TaskStore(self.mat_dir)
        with self.assertRaises(workbench.UserError):
            store.upsert("w_bad", {"步骤": {"nested": "secret"}}, radar_folder="选题雷达-A")
        self.assertFalse(store.file_path.exists())

        store.upsert("w_ok", {"步骤": "downloading"}, radar_folder="选题雷达-A")
        raw = json.loads(store.file_path.read_text(encoding="utf-8"))
        raw["任务"]["选题雷达-A::w_corrupt"] = {
            "任务键": "选题雷达-A::w_corrupt",
            "作品ID": "w_corrupt",
            "所属雷达文件夹": "选题雷达-A",
            "步骤": {"bad": 1},
        }
        raw["任务"]["选题雷达-A::w_not_dict"] = "invalid-entry"
        store.file_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        listed = self._make_app().list_tasks("owner")
        self.assertEqual([(item["workId"], item["step"]) for item in listed["tasks"]], [("w_ok", "interrupted")])
        self.assertEqual(store.get("w_ok", radar_folder="选题雷达-A")["步骤"], "downloading")


class C2aDownloadTranscribeTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.state_dir = self.root / "workbench-state"
        self.mat_dir = self.root / "materials"
        self.confirm = mock.Mock(return_value=True)
        self.opened_files = []

    def _make_app(self, **kwargs):
        app = workbench.Workbench(
            self.state_dir,
            confirm=self.confirm,
            default_material_root=self.mat_dir,
            file_opener=lambda p, reveal=False: self.opened_files.append((Path(p), bool(reveal))),
            download_pause_seconds=kwargs.pop("download_pause_seconds", 0.0),
            **kwargs,
        )
        app.ffmpeg_status = mock.Mock(return_value={"ready": True, "missing": []})
        return app

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def req(path, token="", data=None, method=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{method or ('POST' if data is not None else 'GET')} {path} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp

        self.assertEqual(req("/api/pair/request", data={})[0], 200)
        code = self.confirm.call_args.args[1]
        token = req("/api/pair", data={"code": code})[1]["token"]
        return req, token

    def _seed_job(self, app, owner, wids=("w1", "w2", "w3")):
        job = workbench.Search(owner, (["小升初"], None, None, len(wids), "forward"))
        works = {}
        for idx, wid in enumerate(wids, 1):
            works[wid] = {
                "作品ID": wid,
                "发布时间": f"2026-11-2{idx}T18:00:00+08:00",
                "发布日期": f"2026-11-2{idx}",
                "博主": f"博主{idx}",
                "博主username": f"v2_u{idx}@finder",
                "封面标题": f"标题{idx}",
                "封面标题来源": "平台短标题",
                "视频描述": f"描述{idx}",
                "时长秒": 60,
                "数据": {"点赞": 10 * idx, "评论": idx, "转发": 20 * idx, "红心": 5 * idx,
                       "抓取时间": "2026-11-27T12:00:00+08:00"},
                "命中关键词": ["小升初"],
                "exportId": f"eid_{wid}",
                "objectNonceId": f"nid_{wid}",
            }
        job.result = {
            "模式": "选题雷达",
            "搜索关键词": ["小升初"],
            "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）",
            "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00",
            "各关键词统计": [],
            "提醒": "",
            "作品": works,
        }
        job.done.set()
        app.jobs[job.id] = job
        return job

    def test_already_downloaded_and_verified_skips_network_consent_and_downloader(self):
        from wxc import media, paths, transcribe

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))
        ctx = app.prepare_job_context(owner, job.id)
        sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w1"])
        sub.mkdir(parents=True, exist_ok=True)
        mp4 = sub / "demo.mp4"
        mp4.write_bytes(b"fake-mp4")

        def fake_transcribe(mp4_path, *_args, **_kwargs):
            txt = mp4_path.parent / "原始识别稿.txt"
            info_file = mp4_path.parent / "识别信息.json"
            txt.write_text("普通话识别内容\n", encoding="utf-8")
            info = {"初步判断": "普通话", "判断依据": "测试"}
            info_file.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            return info, {"原始识别稿.txt": txt, "原始识别稿.srt": mp4_path.parent / "原始识别稿.srt"}

        fake_ff = self.root / "ffmpeg"
        fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_ff.chmod(0o755)
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(fake_ff, "test")), \
                mock.patch.object(paths, "find_sensevoice", return_value={"python": Path(sys.executable), "model": Path("/fake/m"), "vad": Path("/fake/v")}), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/fake/m"), "vad": Path("/fake/v")}), \
                mock.patch.object(transcribe, "transcribe_one", side_effect=fake_transcribe), \
                mock.patch.object(service, "start") as svc_start:
            st_plan, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
            self.assertEqual(st_plan, 200)
            self.assertFalse(plan["needsNetwork"])
            self.assertEqual(plan["alreadyReadyCount"], 1)

            st_start, started = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": False})
            self.assertEqual(st_start, 200)
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))
            svc_start.assert_not_called()

            st_list, listed = req("/api/tasks", token=token)
            self.assertEqual(st_list, 200)
            item = listed["tasks"][0]
            self.assertEqual(item["step"], "done")
            self.assertEqual(item["lang"], "普通话")
            self.assertIn("原始识别稿", item["files"])

    def test_three_works_second_fails_and_retry_only_redownloads_second_with_pause_and_single_recovery(self):
        from wxc import media, paths, transcribe

        events = []

        class FakeApi:
            def __init__(self):
                self.next_tid = 100
                self.tasks = {}
                self.create_counts = {}

            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def fetch_feed_profile(self, oid="", **_kw):
                events.append(("fetch", oid))
                return {
                    "id": oid,
                    "createtime": 1795082400,
                    "contact": {"username": f"v2_{oid}@finder", "nickname": "博主"},
                    "objectDesc": {
                        "description": f"视频{oid}",
                        "media": [{"url": "https://secret.example/v?token=secret123", "urlToken": "tok-abc", "videoPlayLen": 60,
                                   "spec": [{"fileFormat": "xWT111", "width": 720, "height": 1280, "fileSize": 1000}]}],
                    },
                }

            def list_tasks(self):
                return list(self.tasks.values())

            def create_tasks(self, objects):
                out = []
                for obj in objects:
                    wid = str(obj["content"]["id"])
                    events.append(("create", wid))
                    self.create_counts[wid] = self.create_counts.get(wid, 0) + 1
                    tid = self.next_tid
                    self.next_tid += 1
                    dl_dir = Path(obj["download_dir"])
                    dl_dir.mkdir(parents=True, exist_ok=True)
                    if wid == "w2" and self.create_counts[wid] == 1:
                        self.tasks[tid] = {"id": tid, "status": 6, "error": "模拟下载失败 https://secret.example?token=bad"}
                    else:
                        mp4 = dl_dir / f"{wid}.mp4"
                        mp4.write_bytes(b"mp4")
                        self.tasks[tid] = {
                            "id": tid, "status": 5, "progress": 100,
                            "files": [{"kind": "video", "file_path": str(mp4)}],
                        }
                    out.append({"code": 0, "data": {"id": tid}})
                return out

            def start_tasks(self, ids):
                return [{"task_id": i, "success": True} for i in ids]

        fake_api = FakeApi()
        app = self._make_app(download_pause_seconds=0.05, api_factory=lambda: fake_api)
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1", "w2", "w3"))

        def fake_start(**_kw):
            events.append(("service_start",))
            return {"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}

        def fake_stop():
            events.append(("service_stop_verified",))
            return {"全部正常": True}

        def fake_transcribe(mp4_path, *_args, **_kwargs):
            events.append(("transcribe", mp4_path.stem))
            txt = mp4_path.parent / "原始识别稿.txt"
            info_file = mp4_path.parent / "识别信息.json"
            txt.write_text("内容\n", encoding="utf-8")
            info = {"初步判断": "普通话", "判断依据": "测试"}
            info_file.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            return info, {"原始识别稿.txt": txt, "原始识别稿.srt": mp4_path.parent / "原始识别稿.srt"}

        fake_ff = self.root / "ffmpeg"
        fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_ff.chmod(0o755)
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", side_effect=fake_start), \
                mock.patch.object(service, "stop_verified", side_effect=fake_stop), \
                mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/fake/m"), "vad": Path("/fake/v")}), \
                mock.patch.object(transcribe, "transcribe_one", side_effect=fake_transcribe):
            _, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1", "w2", "w3"], "mode": "script"})
            self.assertTrue(plan["needsNetwork"])
            # 没同意时拒绝启动
            self.assertEqual(req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": False})[0], 403)
            _, plan2 = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1", "w2", "w3"], "mode": "script"})
            st_start, started = req("/api/tasks/start", token=token, data={"ticket": plan2["ticket"], "agreed": True})
            self.assertEqual(st_start, 200)
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(8))

            # 恢复网络只在全部 3 条下载结束之后、进入转写之前调用 1 次
            stop_idx = events.index(("service_stop_verified",))
            self.assertGreater(stop_idx, events.index(("create", "w3")))
            self.assertLess(stop_idx, events.index(("transcribe", "w1")))
            self.assertEqual(events.count(("service_stop_verified",)), 1)

            listed = {t["workId"]: t for t in req("/api/tasks", token=token)[1]["tasks"]}
            self.assertEqual(listed["w1"]["step"], "done")
            self.assertEqual(listed["w2"]["step"], "failed")
            self.assertEqual(listed["w2"]["failedStep"], "downloading")
            self.assertEqual(listed["w3"]["step"], "done")

            # 任务记录和返回给网页的内容都不含敏感字段
            raw_tasks = app.task_store().file_path.read_text(encoding="utf-8")
            self.assertNotIn("secret.example", raw_tasks)
            self.assertNotIn("secret123", raw_tasks)
            self.assertNotIn("tok-abc", raw_tasks)
            self.assertNotIn("secret.example", json.dumps(listed, ensure_ascii=False))

            # 只重试第 2 条：不重下 w1 和 w3
            events.clear()
            with mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": True, "missing": []}):
                st_r1, r_offer = req("/api/tasks/retry", token=token, data={"workId": "w2", "radarFolder": started["radarFolder"]})
                self.assertEqual(st_r1, 200)
                self.assertTrue(r_offer["needsNetwork"])
                st_r2, r_started = req("/api/tasks/retry", token=token, data={
                    "workId": "w2", "radarFolder": started["radarFolder"], "ticket": r_offer["ticket"], "agreed": True,
                })
            self.assertEqual(st_r2, 200)
            self.assertTrue(app.batch_jobs[r_started["batchId"]].done.wait(8))
            created_on_retry = [ev[1] for ev in events if ev[0] == "create"]
            self.assertEqual(created_on_retry, ["w2"])
            listed_after = {t["workId"]: t for t in req("/api/tasks", token=token)[1]["tasks"]}
            self.assertEqual(listed_after["w2"]["step"], "done")

    def test_cancel_and_close_restore_network_and_mark_interrupted(self):
        events = []
        entered_wait = threading.Event()

        class HangingApi:
            def channels_connected(self):
                entered_wait.set()
                return False

        app = self._make_app(api_factory=HangingApi)
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", side_effect=lambda: (events.append("stop"), {"全部正常": True})[1]):
            _, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
            _, started = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": True})
            self.assertTrue(entered_wait.wait(2))
            req("/api/tasks/cancel", token=token, data={"batchId": started["batchId"]})
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))
            self.assertEqual(events, ["stop"])
            listed = req("/api/tasks", token=token)[1]["tasks"]
            self.assertEqual(listed[0]["step"], "interrupted")

        # C3：21 条不再被旧的 20 条上限拦截
        big_job = self._seed_job(app, owner, wids=tuple(f"x{i}" for i in range(21)))
        status, big_plan = req("/api/tasks/plan", token=token, data={"jobId": big_job.id, "ids": list(big_job.result["作品"]), "mode": "script"})
        self.assertEqual(status, 200)
        self.assertEqual(len(big_plan["items"]), 21)

        # 重开助手能恢复活动任务为 interrupted 并从 /api/tasks 读出
        app.task_store().upsert("w_active", {"步骤": "downloading", "封面标题": "断电恢复"}, radar_folder=started["radarFolder"])
        app_restarted = self._make_app()
        req2, token2 = self._pair(app_restarted)
        restored = {t["workId"]: t for t in req2("/api/tasks", token=token2)[1]["tasks"]}
        self.assertEqual(restored["w_active"]["step"], "interrupted")

    def test_open_file_rejects_outside_and_allows_inside_and_paths_prefers_bundled_runtime(self):
        import tasks as tasks_mod
        from wxc import paths

        app = self._make_app()
        req, token = self._pair(app)
        self.mat_dir.mkdir(parents=True, exist_ok=True)
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        (self.mat_dir / "link.txt").symlink_to(outside)

        for bad in ("../outside.txt", "/etc/passwd", "link.txt", ""):
            self.assertEqual(req("/api/files/open", token=token, data={"path": bad})[0], 403)
        self.assertEqual(self.opened_files, [])

        inside = self.mat_dir / "选题雷达-测试" / "原始识别稿.txt"
        inside.parent.mkdir(parents=True, exist_ok=True)
        inside.write_text("文稿", encoding="utf-8")
        st_ok, res_ok = req("/api/files/open", token=token, data={"path": "选题雷达-测试/原始识别稿.txt", "reveal": True})
        self.assertEqual(st_ok, 200)
        self.assertTrue(res_ok["opened"])
        self.assertEqual(self.opened_files, [(inside.resolve(), True)])

        # paths.py 优先找启动包内置 runtime/bin/ffmpeg 与 runtime/asr-models/
        rt = self.root / "pkg" / "runtime"
        ff = rt / "bin" / ("ffmpeg.exe" if paths.IS_WINDOWS else "ffmpeg")
        ff.parent.mkdir(parents=True, exist_ok=True)
        ff.write_text("#!/bin/sh\n", encoding="utf-8")
        ff.chmod(0o755)
        sv_dir = rt / "asr-models" / paths.SENSEVOICE_MODEL_NAME
        sv_dir.mkdir(parents=True, exist_ok=True)
        (sv_dir / "model.int8.onnx").write_bytes(b"m")
        (sv_dir / "tokens.txt").write_text("a", encoding="utf-8")
        (rt / "asr-models" / "silero_vad.onnx").write_bytes(b"v")

        with mock.patch.dict(os.environ, {"FFMPEG": "", "WXC_SENSEVOICE_DIR": ""}), \
                mock.patch.object(paths, "_bundled_runtime_dir", return_value=rt), \
                mock.patch.object(paths, "_has_sherpa_onnx", return_value=True):
            found_ff, src = paths.find_tool("ffmpeg")
            self.assertEqual(found_ff, ff)
            self.assertEqual(src, "启动包内置")
            found_sv = paths.find_sensevoice()
            self.assertIsNotNone(found_sv)
            self.assertEqual(found_sv["source"], "启动包内置")
            self.assertEqual(found_sv["model"], sv_dir)

        # 下载地址仍按 1 秒间隔向微信请求。
        self.assertEqual(tasks_mod.DOWNLOAD_LOOKUP_INTERVAL, 1.0)

    def test_start_rechecks_and_requires_reconfirm_when_video_missing_after_plan(self):
        from wxc import media

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))
        ctx = app.prepare_job_context(owner, job.id)
        sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w1"])
        sub.mkdir(parents=True, exist_ok=True)
        mp4 = sub / "demo.mp4"
        mp4.write_bytes(b"mp4")

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}):
            st_plan, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
        self.assertEqual(st_plan, 200)
        self.assertFalse(plan["needsNetwork"])

        # 预检后、正式提交前原视频失效被删除
        mp4.unlink()
        with mock.patch.object(service, "start") as svc_start:
            st_start, body = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": False})
        self.assertEqual(st_start, 200)
        svc_start.assert_not_called()
        self.assertTrue(body["reconfirm"])
        self.assertTrue(body["needsNetwork"])
        self.assertTrue(body["ticket"])
        self.assertEqual(len(app.batch_jobs), 0)

    def test_same_date_author_title_do_not_collide_and_video_mode_checks_quality(self):
        import tasks as tasks_mod
        from wxc import media

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = workbench.Search(owner, (["同标题"], None, None, 2, "forward"))
        base = {
            "发布时间": "2026-11-20T18:00:00+08:00",
            "发布日期": "2026-11-20",
            "博主": "悦姐",
            "博主username": "v2_yue@finder",
            "封面标题": "完全相同的标题",
            "封面标题来源": "平台短标题",
            "视频描述": "测试",
            "时长秒": 60,
            "数据": {"点赞": 10, "评论": 2, "转发": 20, "红心": 5, "抓取时间": "2026-11-27T12:00:00+08:00"},
            "命中关键词": ["同标题"],
        }
        job.result = {
            "模式": "选题雷达", "搜索关键词": ["同标题"], "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）", "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00", "各关键词统计": [], "提醒": "",
            "作品": {"w1": {**base, "作品ID": "w1"}, "w2": {**base, "作品ID": "w2"}},
        }
        job.done.set()
        app.jobs[job.id] = job
        ctx = app.prepare_job_context(owner, job.id)

        from wxc.manifest import Manifest, editing
        manifest = Manifest.load(ctx["radar_folder"])
        sub1 = ctx["radar_folder"] / manifest.works["w1"]["文件夹"]
        sub2 = ctx["radar_folder"] / manifest.works["w2"]["文件夹"]
        self.assertNotEqual(sub1, sub2)
        sub1.mkdir(parents=True, exist_ok=True)
        mp4_1 = sub1 / "first.mp4"
        mp4_1.write_bytes(b"mp4-1")
        with editing(ctx["radar_folder"]) as m:
            m.works["w1"]["下载"] = {"状态": "已完成", "MP4": m.rel(mp4_1), "清晰度": "省空间"}

        # w2 目录为空，绝不能借用 w1 的视频；w1 的 360x640 视频在原画下载模式下不可直接复用
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "360x640", "时长秒": 60}):
            res1_script = tasks_mod.inspect_existing_video(ctx["radar_folder"], "w1", base, quality="standard", require_quality=False)
            res1_orig = tasks_mod.inspect_existing_video(ctx["radar_folder"], "w1", base, quality="original", require_quality=True)
            res2 = tasks_mod.inspect_existing_video(ctx["radar_folder"], "w2", base, quality="standard", require_quality=False)
        self.assertTrue(res1_script["ready"])
        self.assertFalse(res1_orig["ready"])
        self.assertFalse(res2["ready"])

    def test_sleep_jump_and_recovery_failure_stop_before_transcribe(self):
        import tasks as tasks_mod
        from wxc import transcribe

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))
        ctx = app.prepare_job_context(owner, job.id)

        # 1) 模拟电脑休眠唤醒（wall clock 相对 monotonic 跳变 > 30s）
        wall_clock = [1000.0]

        class SleepApi:
            def channels_connected(self):
                wall_clock[0] += 80.0
                return False

        batch_sleep = tasks_mod.BatchTaskJob(
            owner,
            material_root=ctx["material_root"],
            radar_folder=ctx["radar_folder"],
            rel_folder=ctx["rel_folder"],
            task_store=ctx["task_store"],
            work_items=[{"work_id": "w1", "work_meta": job.result["作品"]["w1"], "needs_download": True}],
            mode="script",
            pause_seconds=0.0,
            poll_interval=0.01,
            api_factory=SleepApi,
        )
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop_sleep, \
                mock.patch.object(tasks_mod.time, "time", side_effect=lambda: wall_clock[0]):
            batch_sleep.run()
        stop_sleep.assert_called_once()
        snap_sleep = batch_sleep.snapshot()
        self.assertEqual(snap_sleep["items"][0]["step"], "interrupted")
        self.assertIn("休眠", snap_sleep["items"][0]["error"])

        # 2) 网络恢复核对失败时：中止后续转写，任务标 interrupted 且 /api/tasks 返回 recoveryAlert
        class OkDlApi:
            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def fetch_feed_profile(self, oid="", **_kw):
                return {
                    "id": oid, "createtime": 1795082400,
                    "contact": {"username": "v2@finder", "nickname": "博主"},
                    "objectDesc": {"description": "d", "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 60, "spec": []}]},
                }

            def list_tasks(self):
                return [{"id": 1, "status": 5, "progress": 100, "files": [{"kind": "video", "file_path": str(mp4_path)}]}]

            def create_tasks(self, objs):
                Path(objs[0]["download_dir"]).mkdir(parents=True, exist_ok=True)
                mp4_path.parent.mkdir(parents=True, exist_ok=True)
                mp4_path.write_bytes(b"mp4")
                return [{"code": 0, "data": {"id": 1}}]

            def start_tasks(self, ids):
                return [{"task_id": i, "success": True} for i in ids]

        sub = ctx["radar_folder"] / "11.21-博主1-标题1"
        mp4_path = sub / "w1.mp4"
        app.api_factory = OkDlApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": False, "手动处理": "请手动关闭代理 127.0.0.1:2023"}), \
                mock.patch.object(radar.media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(transcribe, "transcribe_one") as tr_mock:
            _, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
            _, started = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": True})
            batch_rec = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch_rec.done.wait(5))
            tr_mock.assert_not_called()

        listed = req("/api/tasks", token=token)[1]
        self.assertIn("未能核对一致", listed["recoveryAlert"])
        self.assertIn("127.0.0.1:2023", listed["recoveryAlert"])
        self.assertEqual(listed["tasks"][0]["step"], "interrupted")
        self.assertEqual(listed["tasks"][0]["errorCode"], "recovery_failed")

    def test_sleep_with_recovery_failure_and_clear_after_verified_recovery(self):
        import tasks as tasks_mod

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))
        self.assertIsNotNone(job)

        # 未核对前选「高清原画」下载应在征求上网设置前就被直接拒绝
        st_orig, body_orig = req("/api/tasks/plan", token=token, data={
            "jobId": job.id, "ids": ["w1"], "mode": "video", "quality": "original",
        })
        self.assertEqual(st_orig, 400)
        self.assertIn("高清原画", body_orig["error"])

        # 同一批里同时发生休眠跳变与网络恢复核对失败
        wall_clock = [1000.0]

        class SleepApi:
            def channels_connected(self):
                wall_clock[0] += 80.0
                return False

        app.api_factory = SleepApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": False, "手动处理": "请手动关闭代理 127.0.0.1:2023"}), \
                mock.patch.object(tasks_mod.time, "time", side_effect=lambda: wall_clock[0]):
            _, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
            _, started = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": True})
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))

        listed_fail = req("/api/tasks", token=token)[1]
        self.assertIn("未能核对一致", listed_fail["recoveryAlert"])
        row = listed_fail["tasks"][0]
        self.assertEqual(row["step"], "interrupted")
        self.assertEqual(row["errorCode"], "recovery_failed")
        self.assertIn("未能核对一致", row["error"])
        self.assertNotIn("已恢复上网设置", row["error"])
        self.assertNotIn("并恢复上网设置", row["error"])

        # 恢复未核对一致期间，后端也拦截继续/重试
        st_blk, blk_body = req("/api/tasks/retry", token=token, data={"workId": "w1", "radarFolder": started["radarFolder"]})
        self.assertEqual(st_blk, 409)
        self.assertIn("核对恢复", blk_body["error"])

        # 之后通过 /api/status 核对本机已真实恢复，旧批次不得把 recoveryAlert 再带回来
        later_ts = (service.now() + datetime.timedelta(seconds=30)).isoformat()
        with mock.patch.object(workbench, "check_environment", return_value={"ready": True, "missing": [], "blocked": [], "notice": "", "error": ""}), \
                mock.patch.object(service, "backup_state", return_value={"状态": "已恢复", "恢复时间": later_ts}), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service.network, "snapshot", return_value=[]), \
                mock.patch.object(service.network, "points_to_us", return_value=False):
            _, status_ok = req("/api/status", token=token)
        self.assertEqual(status_ok["recoveryWarning"], "")

        listed_clean = req("/api/tasks", token=token)[1]
        self.assertEqual(listed_clean["recoveryAlert"], "")
        with mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": True, "missing": []}):
            st_retry, retry_offer = req("/api/tasks/retry", token=token, data={"workId": "w1", "radarFolder": started["radarFolder"]})
        self.assertEqual(st_retry, 200)
        self.assertTrue(retry_offer["needsNetwork"])

    def test_manual_recovery_matching_backup_clears_alert_and_allows_continue(self):
        import tasks as tasks_mod
        from wxc import paths, transcribe

        app = self._make_app()
        req, token = self._pair(app)
        owner = workbench.hashed(token)
        job = self._seed_job(app, owner, wids=("w1",))
        dl_holder = {}

        saved_snap = {
            "后端": "macos",
            "服务": {
                "Wi-Fi": {
                    "网页代理": {"开启": False, "服务器": "", "端口": 0},
                    "安全网页代理": {"开启": False, "服务器": "", "端口": 0},
                    "SOCKS代理": {"开启": False, "服务器": "", "端口": 0},
                    "自动代理": {"开启": False, "网址": ""},
                    "自动发现": False,
                    "绕过列表": [],
                }
            },
        }
        other_snap = {
            "后端": "macos",
            "服务": {
                "Wi-Fi": {
                    "网页代理": {"开启": True, "服务器": "127.0.0.1", "端口": 7897},
                    "安全网页代理": {"开启": True, "服务器": "127.0.0.1", "端口": 7897},
                    "SOCKS代理": {"开启": False, "服务器": "", "端口": 0},
                    "自动代理": {"开启": False, "网址": ""},
                    "自动发现": False,
                    "绕过列表": [],
                }
            },
        }
        # 备份文件保持「待恢复」且不写「已恢复」或新「恢复时间」（模拟用户自己手动关掉代理）
        manual_backup = {
            "状态": "待恢复",
            "备份时间": service.now().isoformat(),
            "备份时已指向采集代理": False,
            "设置": saved_snap,
        }

        wall_clock = [1000.0]

        class SleepApi:
            def channels_connected(self):
                wall_clock[0] += 80.0
                return False

        app.api_factory = SleepApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": False, "手动处理": "请手动关闭代理 127.0.0.1:2023"}), \
                mock.patch.object(tasks_mod.time, "time", side_effect=lambda: wall_clock[0]):
            _, plan = req("/api/tasks/plan", token=token, data={"jobId": job.id, "ids": ["w1"], "mode": "script"})
            _, started = req("/api/tasks/start", token=token, data={"ticket": plan["ticket"], "agreed": True})
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))

        # 1) 设置尚未与原备份一致时，「重新检查环境」不得解除告警，继续仍被拒绝
        pending_env = {"ready": True, "missing": [], "blocked": [], "notice": workbench._PENDING_BACKUP_NOTICE, "error": ""}
        with mock.patch.object(workbench, "check_environment", return_value=pending_env), \
                mock.patch.object(service, "backup_state", return_value=dict(manual_backup)), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service.network, "snapshot", return_value=other_snap):
            _, st_mismatch = req("/api/status", token=token)
        self.assertIn("未能核对一致", st_mismatch["recoveryWarning"])
        self.assertEqual(req("/api/tasks/retry", token=token, data={"workId": "w1", "radarFolder": started["radarFolder"]})[0], 409)

        # 2) 用户按提示手动恢复后：当前设置已与原备份一致且 2023 端口关闭，即使备份仍为「待恢复」也解除告警
        with mock.patch.object(workbench, "check_environment", return_value=pending_env), \
                mock.patch.object(service, "backup_state", return_value=dict(manual_backup)), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service.network, "snapshot", return_value=saved_snap):
            _, st_manual_ok = req("/api/status", token=token)
        self.assertEqual(st_manual_ok["recoveryWarning"], "")
        self.assertEqual(st_manual_ok["notice"], "")

        listed_after = req("/api/tasks", token=token)[1]
        self.assertEqual(listed_after["recoveryAlert"], "")

        # 3) 从网页继续（retry 拿 ticket + agreed=True 提交）走完下载与转写
        class ResumeOkApi:
            def channels_connected(self):
                return True

            def fetch_feed_profile(self, oid="", **_kw):
                return {
                    "id": oid, "createtime": 1795082400,
                    "contact": {"username": "v1@finder", "nickname": "博主1"},
                    "objectDesc": {"description": "d", "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 60, "spec": []}]},
                }

            def list_tasks(self):
                return [{"id": 7, "status": 5, "progress": 100, "files": [{"kind": "video", "file_path": str(dl_holder["mp4"])}]}]

            def create_tasks(self, objs):
                dl_dir = Path(objs[0]["download_dir"])
                dl_dir.mkdir(parents=True, exist_ok=True)
                mp4_file = dl_dir / "w1.mp4"
                mp4_file.write_bytes(b"mp4")
                dl_holder["mp4"] = mp4_file
                return [{"code": 0, "data": {"id": 7}}]

            def start_tasks(self, ids):
                return [{"task_id": i, "success": True} for i in ids]

        def fake_transcribe(mp4, *_a, **_kw):
            raw_file = Path(mp4).with_name("w1-原始识别.txt")
            raw_file.write_text("整理后的识别稿", encoding="utf-8")
            return {"初步判断": "普通话", "判断依据": "测试"}, {transcribe.RAW_TXT: raw_file}

        fake_ff = self.root / "ffmpeg"
        fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_ff.chmod(0o755)
        app.api_factory = ResumeOkApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(radar.media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(fake_ff, "test")), \
                mock.patch.object(paths, "find_sensevoice", return_value={"python": Path(sys.executable), "model": Path("/fake/m"), "vad": Path("/fake/v")}), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/fake/m"), "vad": Path("/fake/v")}), \
                mock.patch.object(transcribe, "transcribe_one", side_effect=fake_transcribe):
            st_r1, offer = req("/api/tasks/retry", token=token, data={"workId": "w1", "radarFolder": started["radarFolder"]})
            self.assertEqual(st_r1, 200)
            self.assertTrue(offer["needsNetwork"])
            st_r2, resumed = req("/api/tasks/retry", token=token, data={
                "workId": "w1", "radarFolder": offer["radarFolder"], "ticket": offer["ticket"], "agreed": True,
            })
            self.assertEqual(st_r2, 200)
            resumed_batch = app.batch_jobs[resumed["batchId"]]
            self.assertTrue(resumed_batch.done.wait(5))

        listed_done = req("/api/tasks", token=token)[1]
        self.assertEqual(listed_done["recoveryAlert"], "")
        self.assertEqual(listed_done["tasks"][0]["step"], "done", resumed_batch.snapshot())


class C2bBloggerPoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.state_dir = self.root / "state"
        self.mat_dir = self.root / "materials"
        self.runtime_dir = self.root / "runtime"
        self.runtime_dir.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {
            "WX_CHANNELS_RUNTIME": str(self.runtime_dir),
            "WXC_SENSEVOICE_DIR": "",
        }))
        self.enterContext(mock.patch.object(workbench.time, "sleep"))
        self.enterContext(mock.patch.object(radar.time, "sleep"))
        self.enterContext(mock.patch.object(radar, "MIN_PAUSE_SECONDS", 0.0))

    def _make_app(self):
        return workbench.Workbench(
            self.state_dir,
            confirm=mock.Mock(return_value=True),
            default_material_root=self.mat_dir,
            async_version_check=False,
            download_pause_seconds=0.0,
        )

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def req_with_token(path, token="", data=None, method=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{method or ('POST' if data is not None else 'GET')} {path} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp

        self.assertEqual(req_with_token("/api/pair/request", data={})[0], 200)
        code = app.pair_request["code"]
        token = req_with_token("/api/pair", data={"code": code})[1]["token"]
        return (lambda route, data=None: req_with_token(route, token=token, data=data)), token

    def test_pool_store_crud_no_bio_and_persists_across_restart(self):
        app = self._make_app()
        req, _ = self._pair(app)

        # 加入博主时即使夹带 简介/bio/signature 也不落盘
        st, body = req("/api/pool/add", {
            "username": "b1@finder",
            "nickname": "越秀升学号",
            "auth": "教育认证",
            "bio": "微信联系 v123456",
            "简介": "不应落盘",
            "note": "优先看",
            "headUrl": "https://qpic.cn/avatar?token=avatar-secret",
        })
        self.assertEqual(st, 200)
        self.assertEqual(len(body["bloggers"]), 1)
        self.assertEqual(body["bloggers"][0]["note"], "优先看")

        pool_file = self.mat_dir / ".工作台" / "博主池.json"
        raw_text = pool_file.read_text(encoding="utf-8")
        self.assertNotIn("v123456", raw_text)
        self.assertNotIn("不应落盘", raw_text)
        self.assertNotIn("简介", raw_text)
        self.assertNotIn("bio", raw_text)
        self.assertNotIn("avatar-secret", raw_text)
        self.assertNotIn("headUrl", raw_text)

        # 改备注、重开助手后仍在、移出
        self.assertEqual(req("/api/pool/note", {"username": "b1@finder", "note": "周更三次"})[0], 200)
        app2 = self._make_app()
        req2, _ = self._pair(app2)
        st_list, listed = req2("/api/pool")
        self.assertEqual(st_list, 200)
        self.assertEqual(listed["bloggers"][0]["note"], "周更三次")

        st_rm, rm_body = req2("/api/pool/remove", {"username": "b1@finder"})
        self.assertEqual(st_rm, 200)
        self.assertTrue(rm_body["removed"])
        self.assertEqual(rm_body["bloggers"], [])

        # .工作台 若被换成外部软链，PoolStore 直接拒绝
        outside = self.root / "outside_meta"
        outside.mkdir()
        shutil.rmtree(self.mat_dir / ".工作台")
        (self.mat_dir / ".工作台").symlink_to(outside)
        self.assertEqual(req2("/api/pool/add", {"username": "b2@finder", "nickname": "X"})[0], 400)

    def test_account_search_nickname_only_similar_tag_and_network_recovery(self):
        app = self._make_app()
        req, _ = self._pair(app)

        class AccountApi:
            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def search_raw(self, kw, next_marker=""):
                return {
                    "errCode": 0,
                    "data": {
                        "infoContinueFlag": 0,
                        "lastBuff": "",
                        "infoList": [
                            {"contact": {"username": "u_match1", "nickname": "越秀升学", "signature": "个人主页", "headUrl": "https://qpic.cn/avatar-1", "authInfo": {"authProfession": "个人", "authType": "personal", "authIconUrl": "https://qpic.cn/auth-personal"}}, "highlightProfession": ""},
                            {"contact": {"username": "u_match2", "nickname": "越秀升学研究所", "signature": "机构号", "authInfo": {"authProfession": "教育机构"}}, "highlightProfession": "教育机构"},
                            {"contact": {"username": "u_bio_only", "nickname": "海珠妈妈", "signature": "专注越秀升学资讯", "authInfo": {}}, "highlightProfession": ""},
                        ],
                    },
                }

        app.api_factory = AccountApi
        # 未经同意直接开搜被拒
        self.assertEqual(req("/api/pool/search-accounts/start", {"ticket": "bad", "agreed": True})[0], 403)

        # 模拟头像图片下载，不访问外网；成功搜索后重开助手仍使用本机图片。
        avatar_bytes = b"\x89PNG\r\n\x1a\n" + b"mock-avatar"
        avatar_response = mock.MagicMock()
        avatar_response.__enter__.return_value.read.return_value = avatar_bytes
        avatar_opener = mock.Mock()
        avatar_opener.open.return_value = avatar_response
        _, offer = req("/api/pool/search-accounts/consent", {"keyword": "越秀升学", "pages": 1})
        with mock.patch.object(workbench.urllib.request, "build_opener", return_value=avatar_opener), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop_mock:
            st_s, started = req("/api/pool/search-accounts/start", {"ticket": offer["ticket"], "agreed": True})
            self.assertEqual(st_s, 200)
            job = app.account_jobs[started["id"]]
            self.assertTrue(job.done.wait(5))
        stop_mock.assert_called_once()

        _, snap = req("/api/pool/search-accounts/progress", {"id": started["id"]})
        self.assertTrue(snap["done"])
        self.assertEqual(snap["totalReturned"], 3)
        self.assertEqual(snap["matchedCount"], 2)
        self.assertIn("微信返回 3 个，昵称含关键词 2 个", snap["note"])
        self.assertEqual([a["username"] for a in snap["accounts"]], ["u_match1", "u_match2"])
        self.assertTrue(all(a["similar"] for a in snap["accounts"]))
        self.assertEqual(snap["accounts"][0]["bio"], "个人主页")
        self.assertNotIn("headUrl", snap["accounts"][0])
        avatar_url = snap["accounts"][0]["avatarUrl"]
        self.assertTrue(avatar_url.startswith("/api/pool/avatar?"))
        self.assertEqual(req(avatar_url), (200, avatar_bytes))
        self.assertEqual(req(avatar_url + "a")[0], 404)
        self.assertEqual(snap["accounts"][1]["avatarUrl"], "")
        self.assertEqual(avatar_opener.open.call_args.args[0].full_url, "https://qpic.cn/avatar-1")
        self.assertEqual(snap["accounts"][0]["authKind"], "personal")
        self.assertEqual(snap["accounts"][0]["authIcon"], "https://qpic.cn/auth-personal")
        req("/api/pool/add", {**snap["accounts"][0], "note": ""})
        stored_pool = app.pool_store().file_path.read_text(encoding="utf-8")
        self.assertNotIn("auth-personal", stored_pool)
        self.assertNotIn("avatar-1", stored_pool)
        self.assertNotIn("avatarUrl", stored_pool)
        self.assertEqual([file.read_bytes() for file in app.avatars.folder.iterdir()], [avatar_bytes])
        app2 = self._make_app()
        req2, _ = self._pair(app2)
        restored_url = req2("/api/pool")[1]["bloggers"][0]["avatarUrl"]
        self.assertEqual(req2(restored_url), (200, avatar_bytes))

    def test_avatar_cache_rejects_outside_hosts_and_non_images(self):
        app = self._make_app()
        invalid = [
            "file:///etc/passwd", "http://127.0.0.1/a", "https://qlogo.cn.example.org/a",
            "https://qlogo.cn@127.0.0.1/a", "https://qlogo.cn:8000/a",
        ]
        with mock.patch.object(workbench.urllib.request, "build_opener") as opener:
            for url in invalid:
                with self.subTest(url=url):
                    app.avatars._save("author", url, 1)
            opener.assert_not_called()
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"<svg/>"
            app.avatars._save("author", "https://wx.qlogo.cn/avatar", 1)
            response.read.return_value = b"GIF89a" + bytes(workbench.AVATAR_MAX_BYTES)
            app.avatars._save("author", "https://wx.qlogo.cn/avatar", 1)
        self.assertEqual(app.avatars.url("author"), "")
        self.assertFalse(app.avatars.folder.exists())

    def test_pool_refresh_fault_tolerance_pinned_toggle_export_and_tasks(self):
        app = self._make_app()
        req, _ = self._pair(app)
        req("/api/pool/add", {"username": "b1@finder", "nickname": "博主甲"})
        req("/api/pool/add", {"username": "b2@finder", "nickname": "博主乙"})
        req("/api/pool/add", {"username": "b3@finder", "nickname": "博主丙"})

        now_ts = int(service.now().timestamp())
        old_ts = int((service.now() - datetime.timedelta(days=120)).timestamp())
        seen_calls = []

        def make_feed(oid, ts, nick, desc, fwd):
            return {
                "id": oid,
                "createtime": ts,
                "contact": {"username": f"{nick}@finder", "nickname": nick},
                "objectDesc": {"description": desc, "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 45, "spec": []}]},
                "forwardCount": fwd,
                "favCount": 10,
                "likeCount": 20,
                "commentCount": 3,
            }

        class PoolApi:
            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def fetch_feeds(self, username, start, end, max_pages=10, pause=0.2, include_pinned=False, max_results=None):
                seen_calls.append((username, include_pinned))
                if username == "b2@finder":
                    raise workbench.UserError("拉取超时")
                if username == "b1@finder":
                    outside = [{"id": "w_pinned", "发布日期": "2026-07-01", "在日期范围内": False}]
                    entries = [make_feed("w_b1", now_ts, "博主甲", "甲近期选题", 80)]
                    if include_pinned:
                        entries.append(make_feed("w_pinned", old_ts, "博主甲", "甲置顶旧稿", 200))
                    return entries, {"博主昵称": "博主甲", "翻页数": 1, "扫描作品数": 2, "已翻完": True, "置顶作品": outside, "提醒": "有1条置顶"}
                return [make_feed("w_b3", now_ts - 3600, "博主丙", "丙近期选题", 120)], {
                    "博主昵称": "博主丙", "翻页数": 1, "扫描作品数": 1, "已翻完": True,
                }

        app.api_factory = PoolApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}):
            # 默认不传 usernames 时刷新整个博主池，且置顶旧作品默认不算进来
            _, offer1 = req("/api/pool/refresh/consent", {"days": 30, "sort": "forward", "includePinned": False})
            self.assertEqual(offer1["bloggerCount"], 3)
            _, st1 = req("/api/pool/refresh/start", {"ticket": offer1["ticket"], "agreed": True})
            job1 = app.jobs[st1["id"]]
            self.assertTrue(job1.done.wait(5))

            _, snap1 = req("/api/pool/refresh/progress", {"id": st1["id"]})
            self.assertEqual([r["id"] for r in snap1["rows"]], ["w_b3", "w_b1"])
            self.assertEqual(len(snap1["failedBloggers"]), 1)
            self.assertEqual(snap1["failedBloggers"][0]["blogger"], "博主乙")
            self.assertIn("拉取超时", snap1["failedBloggers"][0]["reason"])
            self.assertEqual(snap1["pinnedOutsideCount"], 1)
            self.assertFalse(snap1["includePinned"])

            # 允许把置顶旧作品算进来并复查导出 Excel + tasks/plan 复用同一流程
            _, offer2 = req("/api/pool/refresh/consent", {"usernames": ["b1@finder"], "days": 30, "sort": "forward", "includePinned": True})
            _, st2 = req("/api/pool/refresh/start", {"ticket": offer2["ticket"], "agreed": True})
            job2 = app.jobs[st2["id"]]
            self.assertTrue(job2.done.wait(5))
            _, snap2 = req("/api/pool/refresh/progress", {"id": st2["id"]})
            self.assertEqual([r["id"] for r in snap2["rows"]], ["w_pinned", "w_b1"])
            self.assertTrue(snap2["includePinned"])

            xls_bytes = app.export(job2.owner, {"id": st2["id"], "ids": ["w_pinned", "w_b1"], "sort": "forward"})
            self.assertGreater(len(xls_bytes), 500)
            st_plan, plan = req("/api/tasks/plan", {"jobId": st2["id"], "ids": ["w_b1"], "mode": "script"})
            self.assertEqual(st_plan, 200)
            self.assertTrue(plan["needsNetwork"])

    def test_real_fetch_feeds_error_incomplete_and_mid_pagination_cancel(self):
        app = self._make_app()
        req, _ = self._pair(app)
        now_ts = int(service.now().timestamp())
        start = service.now().date() - datetime.timedelta(days=30)
        end = service.now().date()

        # 1) 真实 Api.fetch_feeds 遇到 errCode != 0 与重复 marker 未翻完：必须报 partial 且列出问题博主
        req("/api/pool/add", {"username": "b_err@finder", "nickname": "报错博主"})
        req("/api/pool/add", {"username": "b_rep@finder", "nickname": "卡页博主"})
        req("/api/pool/add", {"username": "b_ok@finder", "nickname": "正常博主"})

        class RealFeedsApi(workbench.Api):
            def __init__(self):
                super().__init__(timeout=1)

            def channels_connected(self):
                return True

            def get(self, path, **query):
                uname = query.get("username")
                if uname == "b_err@finder":
                    return {"data": {"data": {"errCode": -1, "errMsg": "账号主页已限流"}}}
                if uname == "b_rep@finder":
                    # 同一 marker 连续出现，触发 fetch_feeds 已翻完=False + 提醒
                    return {
                        "errCode": 0,
                        "data": {
                            "errCode": 0,
                            "data": {
                                "errCode": 0,
                                "contact": {"nickname": "卡页博主"},
                                "object": [{
                                    "id": "w_rep_1",
                                    "createtime": now_ts,
                                    "contact": {"username": "b_rep@finder", "nickname": "卡页博主"},
                                    "objectDesc": {"description": "第一页", "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 30}]},
                                }],
                                "continueFlag": 1,
                                "lastBuffer": query.get("next_marker") or "same_cursor",
                            },
                        },
                    }
                return {
                    "errCode": 0,
                    "data": {
                        "data": {
                            "contact": {"nickname": "正常博主"},
                            "object": [{
                                "id": "w_ok_1",
                                "createtime": now_ts,
                                "contact": {"username": "b_ok@finder", "nickname": "正常博主"},
                                "objectDesc": {"description": "正常稿件", "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 30}]},
                            }],
                            "continueFlag": 0,
                            "lastBuffer": "",
                        },
                    },
                }

        app.api_factory = RealFeedsApi
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}):
            _, offer = req("/api/pool/refresh/consent", {"days": 30, "sort": "forward"})
            _, st = req("/api/pool/refresh/start", {"ticket": offer["ticket"], "agreed": True})
            job = app.jobs[st["id"]]
            self.assertTrue(job.done.wait(5))
            _, snap = req("/api/pool/refresh/progress", {"id": st["id"]})

        self.assertTrue(snap["partial"])
        failed_by_name = {f["blogger"]: f for f in snap["failedBloggers"]}
        self.assertEqual(set(failed_by_name), {"报错博主", "卡页博主"})
        self.assertIn("限流", failed_by_name["报错博主"]["reason"])
        self.assertIn("重复", failed_by_name["卡页博主"]["reason"])
        self.assertIn("未完成", snap["note"])
        self.assertEqual(sorted(r["id"] for r in snap["rows"]), ["w_ok_1", "w_rep_1"])

        # 2) 多页拉取中途取消：第 1 页刚拉完触发 cancelled，不得再请求第 2 页
        page_calls = []
        entered_page1 = threading.Event()
        release_cancel = threading.Event()

        class MultiPageApi(workbench.Api):
            def __init__(self):
                super().__init__(timeout=1)

            def channels_connected(self):
                return True

            def get(self, path, **query):
                page_calls.append(query.get("next_marker") or "p1")
                if not query.get("next_marker"):
                    entered_page1.set()
                    return {
                        "errCode": 0,
                        "data": {
                            "data": {
                                "contact": {"nickname": "多页博主"},
                                "object": [{
                                    "id": "w_p1",
                                    "createtime": now_ts,
                                    "contact": {"username": "b_multi@finder", "nickname": "多页博主"},
                                    "objectDesc": {"description": "p1", "media": [{"url": "https://x/v", "urlToken": "t", "videoPlayLen": 30}]},
                                }],
                                "continueFlag": 1,
                                "lastBuffer": "p2_cursor",
                            },
                        },
                    }
                return {"errCode": 0, "data": {"data": {"object": [], "continueFlag": 0, "lastBuffer": ""}}}

        app.api_factory = MultiPageApi
        with mock.patch.object(radar, "MIN_PAUSE_SECONDS", 5.0), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}):
            req("/api/pool/add", {"username": "b_multi@finder", "nickname": "多页博主"})
            _, offer_c = req("/api/pool/refresh/consent", {"usernames": ["b_multi@finder"], "days": 30, "sort": "forward"})
            _, st_c = req("/api/pool/refresh/start", {"ticket": offer_c["ticket"], "agreed": True})
            job_c = app.jobs[st_c["id"]]
            self.assertTrue(entered_page1.wait(3))
            req("/api/pool/refresh/cancel", {"id": st_c["id"]})
            self.assertTrue(job_c.done.wait(5))
            _, snap_c = req("/api/pool/refresh/progress", {"id": st_c["id"]})

        self.assertEqual(page_calls, ["p1"])
        self.assertEqual(snap_c["errorCode"], "cancelled")
        self.assertIn("取消", snap_c["error"])


class C2cPolishAndExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.state_dir = self.root / "state"
        self.mat_dir = self.root / "materials"
        self.runtime_dir = self.root / "runtime"
        self.runtime_dir.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {
            "WX_CHANNELS_RUNTIME": str(self.runtime_dir),
            "WXC_SENSEVOICE_DIR": "",
        }))
        self.fake_ff = self.root / "ffmpeg"
        self.fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
        self.fake_ff.chmod(0o755)
        self.opened_files = []

    def _make_app(self, **kwargs):
        kwargs.setdefault(
            "file_opener",
            lambda p, reveal=False: self.opened_files.append((Path(p), bool(reveal))),
        )
        return workbench.Workbench(
            self.state_dir,
            confirm=mock.Mock(return_value=True),
            default_material_root=self.mat_dir,
            async_version_check=False,
            download_pause_seconds=0.0,
            **kwargs,
        )

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def req_raw(path, token="", data=None, method=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{method or ('POST' if data is not None else 'GET')} {path} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp, meta

        self.assertEqual(req_raw("/api/pair/request", data={})[0], 200)
        code = app.pair_request["code"]
        token = req_raw("/api/pair", data={"code": code})[1]["token"]
        return (lambda route, data=None: req_raw(route, token=token, data=data)[:2]), (
            lambda route, data=None: req_raw(route, token=token, data=data)
        ), token

    def _seed_ready_works(self, app, owner, wids=("w1", "w2")):
        works = {}
        for i, wid in enumerate(wids, start=1):
            works[wid] = {
                "作品ID": wid,
                "发布时间": f"2026-11-2{i}T18:00:00+08:00",
                "发布日期": f"2026-11-2{i}",
                "博主": f"示例讲师{i}",
                "封面标题": f"小升初规划{i}",
                "封面标题来源": "平台短标题",
                "视频描述": f"广州小升初摇号攻略{i}",
                "时长秒": 60,
                "数据": {"点赞": 10, "评论": 5, "转发": 100 * i, "红心": 20, "抓取时间": "2026-11-27T12:00:00+08:00"},
                "命中关键词": ["广州小升初"],
            }
        job = workbench.Search(owner, (["广州小升初"], None, None, 10, "forward"))
        job.result = {
            "模式": "选题雷达", "搜索关键词": ["广州小升初"], "来源": "关键词搜视频（搜索方式 19）",
            "范围": "2026-11-01 至 2026-11-27（首尾都含）", "主排序": "forward",
            "抓取时间": "2026-11-27T12:00:00+08:00", "各关键词统计": [], "提醒": "", "作品": works,
        }
        job.done.set()
        app.jobs[job.id] = job
        ctx = app.prepare_job_context(owner, job.id)
        for wid, meta in works.items():
            sub = ctx["radar_folder"] / radar.radar_folder_name(meta)
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "demo.mp4").write_bytes(b"mp4")
            (sub / "原始识别稿.txt").write_text(f"小声初姚浩{wid}的原始识别稿\n", encoding="utf-8")
            (sub / "识别信息.json").write_text(
                json.dumps({"初步判断": "粤语", "判断依据": "测试"}, ensure_ascii=False), encoding="utf-8",
            )
        return job, ctx

    def test_site_deepseek_key_endpoint_and_no_key_in_package_or_colleague_files(self):
        spec = importlib.util.spec_from_file_location("workbench_site_c2c", HELPER / "site.py")
        site_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(site_mod)

        fake_key = "sk-test-demo-secret-999999999999"
        key_file = self.root / "deepseek-api-key"
        key_file.write_text(fake_key + "\n", encoding="utf-8")
        cfg = {
            "helper_port": 8766, "site_port": 8765, "package_version": "C2-20261127-1",
            "deepseek_base_url": "https://api.deepseek.com", "deepseek_model": "deepseek-flash",
        }
        # 启动包内绝不含密钥与密钥文件路径，但含 polish.py、doc_export.py 与独立提示词文件
        pkg_bytes = site_mod.package(cfg, "mac-arm64", asset_base_url="http://192.168.1.10:8765", cache_dir=self.root / "empty-cache")
        with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zf:
            names = zf.namelist()
            self.assertTrue(any(n.endswith("helper/polish.py") for n in names))
            self.assertTrue(any(n.endswith("helper/doc_export.py") for n in names))
            self.assertTrue(any(n.endswith("helper/prompts/mandarin.md") for n in names))
            self.assertTrue(any(n.endswith("helper/prompts/cantonese.md") for n in names))
            for n in names:
                if n.endswith((".py", ".json", ".md")):
                    content = zf.read(n).decode("utf-8", errors="ignore")
                    self.assertNotIn(fake_key, content)
                    self.assertNotIn("deepseek_key_file", content)
                if n.endswith("helper/config.json"):
                    pkg_cfg = json.loads(zf.read(n).decode("utf-8"))
                    self.assertNotIn("lan_polish_token", pkg_cfg)

        # 公司下载页改为持有密钥并仅在受信任 HTTPS 下受认证代调 DeepSeek：普通启动包绝不携带代调凭证
        lan_token = "lan-helper-token-secret-xyz987"
        proxy_calls = []

        def fake_site_deepseek(url, headers, payload, timeout):
            proxy_calls.append((url, headers, payload))
            return 200, {"choices": [{"message": {"content": "【成品稿】\n公司内网代调生成的成品稿。\n\n【需人工核对】\n"}}]}

        site_srv = site_mod.create_site(
            cfg, "http://192.168.1.10:8765", "127.0.0.1",
            cache_dir=self.root / "empty-cache", deepseek_key_file=key_file,
            lan_polish_token=lan_token, deepseek_requester=fake_site_deepseek,
        )
        self.addCleanup(site_srv.server_close)
        # 1) 明文 HTTP 启动时（is_https=False），即使带有效凭证也必须拒绝代调 (403)
        http_listener = SimpleNamespace(
            host_header="192.168.1.10:8765",
            deepseek_key_file=site_srv.deepseek_key_file,
            deepseek_model=site_srv.deepseek_model,
            deepseek_base_url=site_srv.deepseek_base_url,
            lan_polish_token=site_srv.lan_polish_token,
            is_https=False,
            deepseek_requester=site_srv.deepseek_requester,
            download_page=b"", version_payload=b"{}", packages={}, downloader_assets={},
        )
        sock_plain_http = MemoryConnection(
            f"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {lan_token}\r\n\r\n".encode()
        )
        site_mod.SiteHandler(sock_plain_http, ("192.168.1.25", 50000), http_listener)
        self.assertIn(b" 403 ", sock_plain_http.output.getvalue().split(b"\r\n", 1)[0])

        # 调用端也必须拒绝通过明文 HTTP 发送凭证或文稿，且普通启动包（无本机 lan-polish.token）无法调用代调
        import polish as polish_mod

        info_http, note_http = polish_mod.check_lan_proxy("http://192.168.1.10:8765", lan_token)
        self.assertIsNone(info_http)
        self.assertIn("HTTPS", note_http)
        with self.assertRaises(polish_mod.PolishError) as ctx_http_call:
            polish_mod.call_lan_proxy("http://192.168.1.10:8765/api/polish", lan_token, "mandarin", "测试")
        self.assertEqual(ctx_http_call.exception.error_code, "deepseek_auth")

        info_no_tok, note_no_tok = polish_mod.check_lan_proxy("https://192.168.1.10:8765", "")
        self.assertIsNone(info_no_tok)
        self.assertIn("未配置", note_no_tok)

        # 1b) 旧启动包遗留的 lan-polish-token 在升级后必须作废（返回 401），改用独立生成的新凭证 lan-polish-token-v2
        old_token = "old-package-leaked-token-0001"
        legacy_file = key_file.parent / "lan-polish-token"
        legacy_file.write_text(old_token + "\n", encoding="utf-8")
        upgraded_srv = site_mod.create_site(
            cfg, "http://192.168.1.10:8769", "127.0.0.1",
            cache_dir=self.root / "empty-cache", deepseek_key_file=key_file,
        )
        self.addCleanup(upgraded_srv.server_close)
        self.assertNotEqual(upgraded_srv.lan_polish_token, old_token)
        self.assertTrue((key_file.parent / "lan-polish-token-v2").is_file())
        upgraded_listener = SimpleNamespace(
            host_header="192.168.1.10:8765",
            deepseek_key_file=upgraded_srv.deepseek_key_file,
            deepseek_model=upgraded_srv.deepseek_model,
            deepseek_base_url=upgraded_srv.deepseek_base_url,
            lan_polish_token=upgraded_srv.lan_polish_token,
            is_https=True,
            deepseek_requester=fake_site_deepseek,
            download_page=b"", version_payload=b"{}", packages={}, downloader_assets={},
        )
        sock_old_tok = MemoryConnection(
            f"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {old_token}\r\n\r\n".encode()
        )
        site_mod.SiteHandler(sock_old_tok, ("192.168.1.25", 50000), upgraded_listener)
        self.assertIn(b" 401 ", sock_old_tok.output.getvalue().split(b"\r\n", 1)[0])

        # 1c) 带凭证的请求禁止跟随 3xx 跳转（无论是 check_lan_proxy 还是 call_deepseek / call_lan_proxy）
        redirect_targets = []

        from email.message import Message
        import urllib.response

        def fake_https_open(self_handler, req):
            redirect_targets.append(req.full_url)
            hdrs = Message()
            hdrs["Location"] = "http://evil.example.com/steal"
            resp = urllib.response.addinfourl(io.BytesIO(b""), hdrs, req.full_url, code=302)
            resp.msg = "Found"
            return resp

        with mock.patch.object(urllib.request.HTTPSHandler, "https_open", fake_https_open):
            info_redir, note_redir = polish_mod.check_lan_proxy("https://192.168.1.10:8765", lan_token)
            self.assertIsNone(info_redir)
            self.assertIn("跳转", note_redir)
            with self.assertRaises(polish_mod.PolishError) as ctx_redir_ds:
                polish_mod.call_deepseek("sk-personal-99999999", "https://api.deepseek.com", "deepseek-flash", "sys", "user")
            self.assertEqual(ctx_redir_ds.exception.error_code, "deepseek_auth")
            with self.assertRaises(polish_mod.PolishError) as ctx_redir_proxy:
                polish_mod.call_lan_proxy("https://192.168.1.10:8765/api/polish", lan_token, "mandarin", "user")
            self.assertEqual(ctx_redir_proxy.exception.error_code, "deepseek_auth")
        self.assertFalse(any("evil.example.com" in u for u in redirect_targets))

        # 2) 受信任 HTTPS 监听下校验旧接口下线(404)、缺少头(403)、公网 IP(403)、错凭证(401)与合法代调(200)
        listener = SimpleNamespace(
            host_header="192.168.1.10:8765",
            deepseek_key_file=site_srv.deepseek_key_file,
            deepseek_model=site_srv.deepseek_model,
            deepseek_base_url=site_srv.deepseek_base_url,
            lan_polish_token=site_srv.lan_polish_token,
            is_https=True,
            deepseek_requester=site_srv.deepseek_requester,
            download_page=b"", version_payload=b"{}", packages={}, downloader_assets={},
        )

        # 旧 /api/deepseek-key 已彻底下线 (404)，团队密钥永不通过 HTTP 返回
        sock_old = MemoryConnection(
            f"GET /api/deepseek-key HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {lan_token}\r\n\r\n".encode()
        )
        site_mod.SiteHandler(sock_old, ("192.168.1.25", 50000), listener)
        self.assertIn(b" 404 ", sock_old.output.getvalue().split(b"\r\n", 1)[0])
        self.assertNotIn(fake_key.encode(), sock_old.output.getvalue())

        # /api/polish/status：缺少 X-WXC-Helper (403)、公网 IP (403)、缺/错 Bearer 凭证 (401) 均被拒
        sock_no_hdr = MemoryConnection(b"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\n\r\n")
        site_mod.SiteHandler(sock_no_hdr, ("192.168.1.25", 50000), listener)
        self.assertIn(b" 403 ", sock_no_hdr.output.getvalue().split(b"\r\n", 1)[0])

        sock_pub = MemoryConnection(
            f"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {lan_token}\r\n\r\n".encode()
        )
        site_mod.SiteHandler(sock_pub, ("8.8.8.8", 50000), listener)
        self.assertIn(b" 403 ", sock_pub.output.getvalue().split(b"\r\n", 1)[0])

        sock_bad_tok = MemoryConnection(
            b"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer wrong-token\r\n\r\n"
        )
        site_mod.SiteHandler(sock_bad_tok, ("192.168.1.25", 50000), listener)
        self.assertIn(b" 401 ", sock_bad_tok.output.getvalue().split(b"\r\n", 1)[0])

        # 合法助手凭证查状态 (200, no-store, 不含密钥) + POST /api/polish 代调成功（且脱敏联系方式、不返密钥）
        sock_st = MemoryConnection(
            f"GET /api/polish/status HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {lan_token}\r\n\r\n".encode()
        )
        site_mod.SiteHandler(sock_st, ("192.168.1.25", 50000), listener)
        meta_st, body_st = sock_st.output.getvalue().split(b"\r\n\r\n", 1)
        self.assertIn(b" 200 ", meta_st.split(b"\r\n", 1)[0])
        self.assertIn(b"no-store", meta_st.lower())
        self.assertTrue(json.loads(body_st)["available"])
        self.assertNotIn(fake_key.encode(), body_st)

        post_body = json.dumps({"lang": "mandarin", "userPrompt": "原始稿联系邮箱 boss@school.example"}).encode("utf-8")
        sock_post_unauth = MemoryConnection(
            f"POST /api/polish HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nContent-Type: application/json\r\nContent-Length: {len(post_body)}\r\n\r\n".encode()
            + post_body
        )
        site_mod.SiteHandler(sock_post_unauth, ("192.168.1.25", 50000), listener)
        self.assertIn(b" 401 ", sock_post_unauth.output.getvalue().split(b"\r\n", 1)[0])

        sock_post_ok = MemoryConnection(
            f"POST /api/polish HTTP/1.1\r\nHost: 192.168.1.10:8765\r\nX-WXC-Helper: 1\r\nAuthorization: Bearer {lan_token}\r\nContent-Type: application/json\r\nContent-Length: {len(post_body)}\r\n\r\n".encode()
            + post_body
        )
        site_mod.SiteHandler(sock_post_ok, ("192.168.1.25", 50000), listener)
        meta_p, body_p = sock_post_ok.output.getvalue().split(b"\r\n\r\n", 1)
        self.assertIn(b" 200 ", meta_p.split(b"\r\n", 1)[0])
        self.assertIn(b"no-store", meta_p.lower())
        self.assertIn("公司内网代调生成的成品稿", json.loads(body_p)["content"])
        self.assertNotIn(fake_key.encode(), body_p)
        self.assertEqual(len(proxy_calls), 1)
        self.assertEqual(proxy_calls[0][1]["Authorization"], f"Bearer {fake_key}")
        self.assertNotIn("boss@school.example", json.dumps(proxy_calls[0][2], ensure_ascii=False))

    def test_polish_success_skip_existing_repolish_and_four_error_modes(self):
        import polish as polish_mod
        from wxc import media, paths, transcribe

        fake_key = "sk-test-memory-only-secret-123456"
        sent_payloads = []

        def ok_requester(url, headers, payload, timeout):
            sent_payloads.append((url, headers, payload))
            sys_msg = payload["messages"][0]["content"]
            if "粤语逐字稿" in sys_msg:
                return 200, {"choices": [{"message": {"content": "【成品稿】\n广州小升初摇号粤语版。\n\n【需人工核对】\n"}}]}
            return 200, {"choices": [{"message": {"content": "【成品稿】\n广州小升初摇号普通话成品稿。\n\n【需人工核对】\n[00:00:12] “小声初” → 写成“小升初”，确认一下"}}]}

        app = self._make_app(
            deepseek_key_fetcher=lambda: ({"api_key": fake_key, "model": "deepseek-flash", "base_url": "https://api.deepseek.com"}, ""),
            deepseek_requester=ok_requester,
        )
        req, _, token = self._pair(app)
        owner = workbench.hashed(token)
        job, ctx = self._seed_ready_works(app, owner, wids=("w1", "w2"))

        # 预先给 w2 放一份人工改过的 脚本文案.txt，验证绝不覆盖
        w2_sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w2"])
        manual_script = w2_sub / "脚本文案.txt"
        manual_script.write_text("人工精修版本，不得覆盖\n", encoding="utf-8")

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(paths, "find_sensevoice", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, plan = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w1", "w2"], "mode": "script", "draftLang": "mandarin"})
            self.assertFalse(plan["needsNetwork"])
            _, started = req("/api/tasks/start", {"ticket": plan["ticket"], "agreed": False})
            batch = app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))

        # 验证只给 w1 发了 1 次请求，且只发识别稿与描述、不发 username；w2 已有成品稿跳过不覆盖
        self.assertEqual(len(sent_payloads), 1)
        self.assertEqual(sent_payloads[0][2]["model"], "deepseek-flash")
        self.assertEqual(manual_script.read_text(encoding="utf-8"), "人工精修版本，不得覆盖\n")

        w1_sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w1"])
        self.assertIn("普通话成品稿", (w1_sub / "脚本文案.txt").read_text(encoding="utf-8"))
        self.assertIn("[00:00:12]", (w1_sub / "识别过程" / "需人工核对.txt").read_text(encoding="utf-8"))
        self.assertFalse((w1_sub / "需人工核对.txt").exists())

        # 同事电脑上所有持久化文件与返回给网页的数据里，绝不能出现密钥
        listed = req("/api/tasks")[1]
        self.assertNotIn(fake_key, json.dumps(listed, ensure_ascii=False))
        for p in [*self.state_dir.rglob("*"), *self.mat_dir.rglob("*")]:
            if p.is_file():
                self.assertNotIn(fake_key, p.read_text(encoding="utf-8", errors="ignore"))

        by_wid = {t["workId"]: t for t in listed["tasks"]}
        self.assertEqual(by_wid["w1"]["step"], "done")
        self.assertIn("普通话稿", by_wid["w1"]["files"])
        self.assertIn("需人工核对", by_wid["w1"]["files"])
        self.assertEqual(by_wid["w2"]["step"], "done")
        self.assertIn("已有，跳过", by_wid["w2"]["note"])

        # 未确认 repolish 返回 400；确认后才覆盖 w2 的 脚本文案.txt
        self.assertEqual(req("/api/tasks/repolish", {"workId": "w2", "radarFolder": ctx["rel_folder"], "confirmed": False})[0], 400)
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            st_rp, rp = req("/api/tasks/repolish", {"workId": "w2", "radarFolder": ctx["rel_folder"], "draftLang": "mandarin", "confirmed": True})
            self.assertEqual(st_rp, 200)
            self.assertTrue(app.batch_jobs[rp["batchId"]].done.wait(5))
        self.assertIn("普通话成品稿", manual_script.read_text(encoding="utf-8"))

        # 验证三种异常：超时（仅单条失败不挡后续）、余额不足（整批停）、密钥失效（整批停）+ 无密钥降级
        for case_name, req_fn, key_fn, expect_code, expect_calls in [
            ("timeout", lambda *a: (_ for _ in ()).throw(TimeoutError("timed out")),
             lambda: ({"api_key": fake_key}, ""), "deepseek_timeout", 2),
            ("balance", lambda *a: (402, {"error": {"message": "Insufficient Balance"}}),
             lambda: ({"api_key": fake_key}, ""), "deepseek_balance", 1),
            ("auth", lambda *a: (401, {"error": {"message": "invalid_api_key"}}),
             lambda: ({"api_key": fake_key}, ""), "deepseek_auth", 1),
            ("offline", lambda *a: (200, {}),
             lambda: (None, "不在公司网络，先出原始识别稿"), "", 0),
        ]:
            calls = [0]

            def counted_req(*a, _fn=req_fn):
                calls[0] += 1
                return _fn(*a)

            sub_dir = self.root / f"case-{case_name}"
            app_c = workbench.Workbench(
                sub_dir / "state", confirm=mock.Mock(return_value=True),
                default_material_root=sub_dir / "mat", async_version_check=False,
                download_pause_seconds=0.0, deepseek_key_fetcher=key_fn, deepseek_requester=counted_req,
            )
            req_c, _, tok_c = self._pair(app_c)
            job_c, _ = self._seed_ready_works(app_c, workbench.hashed(tok_c), wids=("w1", "w2"))
            with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                    mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                    mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
                _, pl = req_c("/api/tasks/plan", {"jobId": job_c.id, "ids": ["w1", "w2"], "mode": "script", "draftLang": "mandarin"})
                _, st = req_c("/api/tasks/start", {"ticket": pl["ticket"], "agreed": False})
                self.assertTrue(app_c.batch_jobs[st["batchId"]].done.wait(5))
            self.assertEqual(calls[0], expect_calls, case_name)
            items_c = req_c("/api/tasks")[1]["tasks"]
            if case_name == "offline":
                self.assertTrue(all(t["step"] == "done" and "不在公司网络" in t["note"] and "原始识别稿" in t["files"] for t in items_c))
            else:
                self.assertTrue(all(t["step"] == "failed" and t["errorCode"] == expect_code and "原始识别稿" in t["files"] for t in items_c))

    def test_export_docx_txt_bom_zip_merged_and_reject_outside_path(self):
        app = self._make_app()
        req, req_raw, token = self._pair(app)
        owner = workbench.hashed(token)
        job, ctx = self._seed_ready_works(app, owner, wids=("w1", "w2"))
        store = app.task_store()
        for wid in ("w1", "w2"):
            meta = job.result["作品"][wid]
            sub = ctx["radar_folder"] / radar.radar_folder_name(meta)
            doc_file = sub / "脚本文案.txt"
            doc_file.write_text(f"各位广州家长大家好，这是{wid}的普通话成品稿。\n第二段内容。", encoding="utf-8")
            rel = doc_file.resolve().relative_to(self.mat_dir.resolve()).as_posix()
            store.upsert(wid, {
                "封面标题": meta["封面标题"], "博主": meta["博主"], "发布日期": meta["发布日期"],
                "步骤": "done", "结果文件": {"普通话稿": rel},
            }, radar_folder=ctx["rel_folder"])

        # 1) 单条导出 .docx：合法 ZIP 结构且 word/document.xml 含正确中文
        st_d, docx_bytes, meta_d = req_raw("/api/scripts/export", {
            "items": [{"workId": "w1", "radarFolder": ctx["rel_folder"]}],
            "format": "docx", "content": "mandarin",
        })
        self.assertEqual(st_d, 200)
        self.assertIn(b"wordprocessingml.document", meta_d)
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            self.assertIn("word/document.xml", zf.namelist())
            xml_text = zf.read("word/document.xml").decode("utf-8")
            self.assertIn("各位广州家长大家好，这是w1的普通话成品稿。", xml_text)
            self.assertIn("转发数：100", xml_text)

        # 2) 单条导出 .txt：带 UTF-8 BOM
        st_t, txt_bytes, _ = req_raw("/api/scripts/export", {
            "items": [{"workId": "w1", "radarFolder": ctx["rel_folder"]}],
            "format": "txt", "content": "mandarin",
        })
        self.assertEqual(st_t, 200)
        self.assertTrue(txt_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertIn("w1的普通话成品稿", txt_bytes.decode("utf-8-sig"))

        # 3) 多条导出 ZIP（2 篇）与合并 .docx（2 篇）
        both_items = [
            {"workId": "w1", "radarFolder": ctx["rel_folder"]},
            {"workId": "w2", "radarFolder": ctx["rel_folder"]},
        ]
        st_z, zip_bytes, _ = req_raw("/api/scripts/export", {
            "items": both_items, "format": "docx", "content": "mandarin", "multiMode": "zip",
        })
        self.assertEqual(st_z, 200)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertEqual(len(zf.namelist()), 2)
            self.assertTrue(all(n.endswith(".docx") for n in zf.namelist()))

        st_m, merged_bytes, _ = req_raw("/api/scripts/export", {
            "items": both_items, "format": "txt", "content": "mandarin", "multiMode": "merged",
        })
        self.assertEqual(st_m, 200)
        merged_text = merged_bytes.decode("utf-8-sig")
        self.assertIn("w1的普通话成品稿", merged_text)
        self.assertIn("w2的普通话成品稿", merged_text)
        self.assertIn("转发数：200", merged_text)

        # 4) 导出只允许任务已登记稿件，按任意路径读取（含素材外、软链、私有密钥文件）一律返回 403
        outside = self.root / "secret.txt"
        outside.write_text("top-secret", encoding="utf-8")
        (self.mat_dir / "bad-link.txt").symlink_to(outside)
        for bad in ("../secret.txt", "/etc/passwd", "bad-link.txt", "personal-deepseek.key"):
            self.assertEqual(req("/api/scripts/export", {
                "items": [{"path": bad}], "format": "txt", "content": "mandarin",
            })[0], 403)

        # 5) 助手私有配置目录不可设为素材目录，且 open/export 拒绝访问私有目录
        self.assertEqual(req("/api/ai-key/save", {"apiKey": "sk-private-key-isolation-9999"})[0], 200)
        for priv_dir in (
            str(self.state_dir),
            str(self.state_dir / "sub"),
            str(Path.home() / ".wxc-workbench"),
            str(Path.home() / ".wx-channels"),
            str(Path.home() / ".wxc-site"),
        ):
            self.assertEqual(req("/api/material-dir", {"path": priv_dir})[0], 400)

        # 即使 state.json 被手工篡改指向 state_dir，material_dir() 也会拒绝回退，且 open_file/export 绝不能读到密钥
        app.save_state({"material_dir": str(self.state_dir)})
        self.assertNotEqual(app.material_dir(), self.state_dir.resolve())
        self.assertEqual(req("/api/files/open", {"path": "personal-deepseek.key"})[0], 404)
        (self.mat_dir / "key-link.txt").symlink_to(self.state_dir / "personal-deepseek.key")
        self.assertEqual(req("/api/files/open", {"path": "key-link.txt"})[0], 403)
        self.assertEqual(self.opened_files, [])

        # 6) 个人密钥直连只发受信任的 DeepSeek HTTPS 地址（拒绝 HTTP 或非官方域名）
        import polish as polish_mod

        called_untrusted = [0]
        for bad_base in ("http://api.deepseek.com", "https://evil.example.com", "https://api.deepseek.com.evil.com"):
            with self.assertRaises(polish_mod.PolishError) as ctx_bad_url:
                polish_mod.call_deepseek(
                    "sk-personal-99999999", bad_base, "deepseek-flash", "sys", "user",
                    requester=lambda *a: (called_untrusted.__setitem__(0, called_untrusted[0] + 1) or (200, {})),
                )
            self.assertEqual(ctx_bad_url.exception.error_code, "deepseek_auth")
        self.assertEqual(called_untrusted[0], 0)

    def test_personal_deepseek_key_local_only_masked_priority_and_clear(self):
        from wxc import media, paths, transcribe

        personal_key = "sk-personal-only-9876543210"
        company_key = "sk-demo-lan-1111111111"
        company_fetch_calls = [0]
        seen_auth = []

        def company_fetcher():
            company_fetch_calls[0] += 1
            return {"api_key": company_key, "model": "deepseek-flash", "base_url": "https://api.deepseek.com"}, ""

        def fake_requester(url, headers, payload, timeout):
            seen_auth.append(headers.get("Authorization", ""))
            return 200, {"choices": [{"message": {"content": "【成品稿】\n测试成品稿。\n\n【需人工核对】\n"}}]}

        app = self._make_app(deepseek_key_fetcher=company_fetcher, deepseek_requester=fake_requester)
        req, _, token = self._pair(app)
        owner = workbench.hashed(token)

        # 初始无个人密钥
        st0, body0 = req("/api/ai-key")
        self.assertEqual(st0, 200)
        self.assertFalse(body0["hasPersonalKey"])
        self.assertEqual(body0["masked"], "")

        # 非法格式被拒 (400)
        for bad_key in ("short", "sk-has space 1234", "sk-中文密钥123456"):
            self.assertEqual(req("/api/ai-key/save", {"apiKey": bad_key})[0], 400)

        # 保存个人密钥：仅存本机 state_dir 且 0o600，接口只返掩码绝不返明文
        st_save, body_save = req("/api/ai-key/save", {"apiKey": personal_key})
        self.assertEqual(st_save, 200)
        self.assertTrue(body_save["hasPersonalKey"])
        self.assertEqual(body_save["masked"], "sk-****3210")
        self.assertNotIn(personal_key, json.dumps(body_save))

        st_get, body_get = req("/api/ai-key")
        self.assertEqual(st_get, 200)
        self.assertTrue(body_get["hasPersonalKey"])
        self.assertEqual(body_get["masked"], "sk-****3210")
        self.assertNotIn(personal_key, json.dumps(body_get))

        key_file = self.state_dir / "personal-deepseek.key"
        self.assertTrue(key_file.is_file())
        if os.name != "nt":
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)

        # 有个人密钥时优先用个人密钥，不访问公司内网接口；且密钥绝不写入素材目录/任务记录/state.json
        job, ctx = self._seed_ready_works(app, owner, wids=("w1",))
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, plan = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w1"], "mode": "script", "draftLang": "mandarin"})
            _, started = req("/api/tasks/start", {"ticket": plan["ticket"], "agreed": False})
            self.assertTrue(app.batch_jobs[started["batchId"]].done.wait(5))

        self.assertEqual(company_fetch_calls[0], 0)
        self.assertEqual(seen_auth, [f"Bearer {personal_key}"])
        self.assertNotIn(personal_key, json.dumps(req("/api/tasks")[1], ensure_ascii=False))
        self.assertNotIn(personal_key, (self.state_dir / "state.json").read_text(encoding="utf-8"))
        for p in self.mat_dir.rglob("*"):
            if p.is_file():
                self.assertNotIn(personal_key, p.read_text(encoding="utf-8", errors="ignore"))

        # 清除个人密钥后删除本地文件，重新整理回退到公司内网密钥
        st_clr, body_clr = req("/api/ai-key/save", {"apiKey": ""})
        self.assertEqual(st_clr, 200)
        self.assertFalse(body_clr["hasPersonalKey"])
        self.assertFalse(key_file.exists())

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            st_rp, rp = req("/api/tasks/repolish", {
                "workId": "w1", "radarFolder": ctx["rel_folder"], "draftLang": "mandarin", "confirmed": True,
            })
            self.assertEqual(st_rp, 200)
            self.assertTrue(app.batch_jobs[rp["batchId"]].done.wait(5))

        self.assertEqual(company_fetch_calls[0], 1)
        self.assertEqual(seen_auth[-1], f"Bearer {company_key}")

    def test_draft_lang_narrowed_by_detected_language(self):
        import tasks
        from wxc import media, paths, transcribe

        self.assertEqual(tasks.effective_draft_lang("both", "粤语"), "both")
        self.assertEqual(tasks.effective_draft_lang("cantonese", "混合"), "cantonese")
        for label in ("普通话", "其他", "", None):
            self.assertEqual(tasks.effective_draft_lang("both", label), "mandarin")
            self.assertEqual(tasks.effective_draft_lang("cantonese", label), "mandarin")
        self.assertEqual(tasks.effective_draft_lang("none", "普通话"), "none")

        prompts = []

        def requester(url, headers, payload, timeout):
            sys_msg = payload["messages"][0]["content"]
            prompts.append("粤语" if "粤语逐字稿" in sys_msg else "普通话")
            return 200, {"choices": [{"message": {"content": "【成品稿】\n成稿。\n\n【需人工核对】\n无"}}]}

        app = self._make_app(
            deepseek_key_fetcher=lambda: ({"api_key": "sk-test-lang-narrow-123456", "model": "deepseek-flash",
                                           "base_url": "https://api.deepseek.com"}, ""),
            deepseek_requester=requester,
        )
        req, _, token = self._pair(app)
        owner = workbench.hashed(token)
        job, ctx = self._seed_ready_works(app, owner, wids=("w1", "w2"))
        subs = {wid: ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"][wid]) for wid in ("w1", "w2")}
        (subs["w1"] / "识别信息.json").write_text(
            json.dumps({"初步判断": "普通话", "判断依据": "测试"}, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, pl = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w1", "w2"], "mode": "script", "draftLang": "both"})
            _, st = req("/api/tasks/start", {"ticket": pl["ticket"], "agreed": False})
            self.assertTrue(app.batch_jobs[st["batchId"]].done.wait(10))
        # 普通话视频选“两份都要”只出普通话稿；粤语视频两份都出；DeepSeek 共调 3 次
        self.assertTrue((subs["w1"] / "脚本文案.txt").is_file())
        self.assertFalse((subs["w1"] / "粤语逐字稿.txt").exists())
        self.assertTrue((subs["w2"] / "脚本文案.txt").is_file())
        self.assertTrue((subs["w2"] / "粤语逐字稿.txt").is_file())
        self.assertEqual(sorted(prompts), ["普通话", "普通话", "粤语"])

    def test_polish_redacts_contacts_preserves_partial_review_blank_file_and_bad_200_isolation(self):
        from wxc import media, paths, transcribe

        fake_key = "sk-test-review-fixes-123456"
        sent_user_msgs = []
        attempt = [0]

        # 1) 联系方式脱敏 + 两份稿件部分成功保留核对项 + 重试仅补缺失稿件并合并核对项
        def both_requester(url, headers, payload, timeout):
            sent_user_msgs.append(payload["messages"][1]["content"])
            sys_msg = payload["messages"][0]["content"]
            attempt[0] += 1
            if "粤语逐字稿" in sys_msg and attempt[0] == 2:
                raise TimeoutError("cantonese timeout on first try")
            if "粤语逐字稿" in sys_msg:
                return 200, {"choices": [{"message": {"content": "【成品稿】\n广州小升初粤语成稿。\n\n【需人工核对】\n[00:00:20] 粤语核对乙"}}]}
            return 200, {"choices": [{"message": {"content": "【成品稿】\n广州小升初普通话成稿。\n\n【需人工核对】\n[00:00:05] 普通话核对甲"}}]}

        app = self._make_app(
            deepseek_key_fetcher=lambda: ({"api_key": fake_key, "model": "deepseek-flash", "base_url": "https://api.deepseek.com"}, ""),
            deepseek_requester=both_requester,
        )
        req, _, token = self._pair(app)
        owner = workbench.hashed(token)
        job, ctx = self._seed_ready_works(app, owner, wids=("w1", "w2"))

        # 往 w1 的视频描述、原始识别稿、字幕里放入模拟联系方式（同时更新已落盘的雷达结果.json）
        from wxc.manifest import RAW_SRT

        job.result["作品"]["w1"]["视频描述"] = "越秀期中 联系邮箱 teacher@demo-edu.example 微信：gz_edu_888"
        radar_json_path = ctx["radar_folder"] / "雷达结果.json"
        radar_doc = json.loads(radar_json_path.read_text(encoding="utf-8"))
        radar_doc["作品"]["w1"]["视频描述"] = job.result["作品"]["w1"]["视频描述"]
        radar_json_path.write_text(json.dumps(radar_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        w1_sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w1"])
        (w1_sub / "原始识别稿.txt").write_text("各位家长加我手机 13812345678 或发 raw-contact@demo-edu.example 咨询 020-87654321", encoding="utf-8")
        (w1_sub / RAW_SRT).write_text("1\n00:00:01,000 --> 00:00:05,000\n加VX: srt_wx_9999 或看 https://contact.example/me\n", encoding="utf-8")

        # 往 w2 放入一份空白 0 字节 脚本文案.txt，验证未确认时不被覆盖
        w2_sub = ctx["radar_folder"] / radar.radar_folder_name(job.result["作品"]["w2"])
        blank_script = w2_sub / "脚本文案.txt"
        blank_script.write_text("", encoding="utf-8")

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, pl = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w1"], "mode": "script", "draftLang": "both"})
            _, st = req("/api/tasks/start", {"ticket": pl["ticket"], "agreed": False})
            self.assertTrue(app.batch_jobs[st["batchId"]].done.wait(5))

        # 验证联系方式全部脱敏且未进入 DeepSeek 请求，同时 SRT 时间戳保留
        self.assertTrue(sent_user_msgs)
        for leak in ("teacher@demo-edu.example", "raw-contact@demo-edu.example", "13812345678", "020-87654321", "gz_edu_888", "srt_wx_9999", "contact.example"):
            self.assertNotIn(leak, sent_user_msgs[0])
        self.assertIn("00:00:01,000 --> 00:00:05,000", sent_user_msgs[0])

        # 普通话稿成功、粤语稿超时：普通话稿与「普通话核对甲」必须已经立即落盘并登记到任务记录
        self.assertTrue((w1_sub / "脚本文案.txt").is_file())
        self.assertFalse((w1_sub / "粤语逐字稿.txt").exists())
        review_file = w1_sub / "识别过程" / "需人工核对.txt"
        self.assertTrue(review_file.is_file())
        self.assertIn("普通话核对甲", review_file.read_text(encoding="utf-8"))
        w1_row = {t["workId"]: t for t in req("/api/tasks")[1]["tasks"]}["w1"]
        self.assertEqual(w1_row["step"], "failed")
        self.assertIn("普通话稿", w1_row["files"])
        self.assertIn("需人工核对", w1_row["files"])

        # 重试 w1：跳过普通话稿，只补粤语稿，且 需人工核对.txt 同时保留「普通话核对甲」和「粤语核对乙」
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            st_retry, retry_body = req("/api/tasks/retry", {"workId": "w1", "radarFolder": ctx["rel_folder"]})
            self.assertEqual(st_retry, 200)
            self.assertTrue(app.batch_jobs[retry_body["batchId"]].done.wait(5))
        self.assertEqual(attempt[0], 3)  # 第 3 次只补了粤语稿，未重复调普通话稿
        self.assertTrue((w1_sub / "粤语逐字稿.txt").is_file())
        review_after = review_file.read_text(encoding="utf-8")
        self.assertIn("普通话核对甲", review_after)
        self.assertIn("粤语核对乙", review_after)

        # 2) 验证 w2 已有空白 0 字节成品稿在未确认时不被覆盖
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, pl2 = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w2"], "mode": "script", "draftLang": "mandarin"})
            _, st2 = req("/api/tasks/start", {"ticket": pl2["ticket"], "agreed": False})
            self.assertTrue(app.batch_jobs[st2["batchId"]].done.wait(5))
        self.assertEqual(blank_script.read_text(encoding="utf-8"), "")
        self.assertEqual(attempt[0], 3)  # 没调 DeepSeek

        # 3) 验证第一条返回 HTTP 200 但正文结构异常（message 非 dict）时只标单条失败，下一条仍正常出稿
        bad_dir = self.root / "bad-200-case"
        bad_calls = [0]

        def malformed_then_ok(url, headers, payload, timeout):
            bad_calls[0] += 1
            if bad_calls[0] == 1:
                return 200, {"choices": [{"message": "not-a-dict"}]}
            return 200, {"choices": [{"message": {"content": "【成品稿】\n第二条正常成稿。\n\n【需人工核对】\n"}}]}

        app_bad = workbench.Workbench(
            bad_dir / "state", confirm=mock.Mock(return_value=True),
            default_material_root=bad_dir / "mat", async_version_check=False,
            download_pause_seconds=0.0,
            deepseek_key_fetcher=lambda: ({"api_key": fake_key}, ""),
            deepseek_requester=malformed_then_ok,
        )
        req_b, _, tok_b = self._pair(app_bad)
        job_b, ctx_b = self._seed_ready_works(app_bad, workbench.hashed(tok_b), wids=("w1", "w2"))
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, pl_b = req_b("/api/tasks/plan", {"jobId": job_b.id, "ids": ["w1", "w2"], "mode": "script", "draftLang": "mandarin"})
            _, st_b = req_b("/api/tasks/start", {"ticket": pl_b["ticket"], "agreed": False})
            self.assertTrue(app_bad.batch_jobs[st_b["batchId"]].done.wait(5))

        rows_b = {t["workId"]: t for t in req_b("/api/tasks")[1]["tasks"]}
        self.assertEqual(rows_b["w1"]["step"], "failed")
        self.assertEqual(rows_b["w1"]["errorCode"], "deepseek_error")
        self.assertIn("原始识别稿", rows_b["w1"]["files"])
        self.assertEqual(rows_b["w2"]["step"], "done")
        self.assertIn("普通话稿", rows_b["w2"]["files"])

        # 4) 长稿（超过 18000 字）不静默截断，直接保留原稿并提示整理未完成；DeepSeek 返回 finish_reason="length" 也不把半份稿标为成品
        long_dir = self.root / "long-and-length-case"
        long_calls = [0]

        def length_then_ok(url, headers, payload, timeout):
            long_calls[0] += 1
            if long_calls[0] == 1:
                return 200, {"choices": [{"finish_reason": "length", "message": {"content": "【成品稿】\n写到一半就断了"}}]}
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": "【成品稿】\n第三条完整成稿。\n\n【需人工核对】\n"}}]}

        app_l = workbench.Workbench(
            long_dir / "state", confirm=mock.Mock(return_value=True),
            default_material_root=long_dir / "mat", async_version_check=False,
            download_pause_seconds=0.0,
            deepseek_key_fetcher=lambda: ({"api_key": fake_key}, ""),
            deepseek_requester=length_then_ok,
        )
        req_l, _, tok_l = self._pair(app_l)
        job_l, ctx_l = self._seed_ready_works(app_l, workbench.hashed(tok_l), wids=("w1", "w2", "w3"))
        # w1 超长原稿（18500 字）
        w1_long_sub = ctx_l["radar_folder"] / radar.radar_folder_name(job_l.result["作品"]["w1"])
        (w1_long_sub / "原始识别稿.txt").write_text("广" * 18500, encoding="utf-8")
        w2_trunc_sub = ctx_l["radar_folder"] / radar.radar_folder_name(job_l.result["作品"]["w2"])

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}):
            _, pl_l = req_l("/api/tasks/plan", {"jobId": job_l.id, "ids": ["w1", "w2", "w3"], "mode": "script", "draftLang": "mandarin"})
            _, st_l = req_l("/api/tasks/start", {"ticket": pl_l["ticket"], "agreed": False})
            self.assertTrue(app_l.batch_jobs[st_l["batchId"]].done.wait(5))

        # w1 未调 DeepSeek 且不落盘残缺成品稿；w2 触发 finish_reason=length 不落盘半份稿；w3 正常完成
        self.assertEqual(long_calls[0], 2)
        self.assertFalse((w1_long_sub / "脚本文案.txt").exists())
        self.assertFalse((w2_trunc_sub / "脚本文案.txt").exists())
        rows_l = {t["workId"]: t for t in req_l("/api/tasks")[1]["tasks"]}
        self.assertEqual(rows_l["w1"]["step"], "failed")
        self.assertEqual(rows_l["w1"]["errorCode"], "deepseek_too_long")
        self.assertIn("原始识别稿", rows_l["w1"]["files"])
        self.assertEqual(rows_l["w2"]["step"], "failed")
        self.assertEqual(rows_l["w2"]["errorCode"], "deepseek_truncated")
        self.assertIn("原始识别稿", rows_l["w2"]["files"])
        self.assertEqual(rows_l["w3"]["step"], "done")
        self.assertIn("普通话稿", rows_l["w3"]["files"])

    def test_no_audio_track_is_skipped_but_damaged_video_is_an_error(self):
        from wxc import transcribe
        for diagnostic, expected in (("Output file does not contain any stream", transcribe.NoSpeechError),
                                     ("Invalid data found", workbench.UserError)):
            with self.subTest(diagnostic=diagnostic), mock.patch.object(
                    transcribe.subprocess, "run", return_value=SimpleNamespace(returncode=1, stderr=diagnostic)):
                with self.assertRaises(expected) as caught:
                    transcribe.transcribe_one(self.root / "video.mp4", "ffmpeg", None, None, 1, 0, "auto", "")
                self.assertIs(type(caught.exception), expected)

    def test_picker_reports_launch_failure_and_windows_waits_for_web_process(self):
        with mock.patch.object(workbench.sys, "platform", "darwin"), mock.patch.object(
                workbench.subprocess, "run", return_value=SimpleNamespace(returncode=1)):
            with self.assertRaises(workbench.UserError):
                workbench.pick_material_directory()
        with mock.patch.object(workbench.subprocess, "run", side_effect=[
                SimpleNamespace(returncode=0, stdout=text) for text in ("", "", '"WeChatAppEx.exe","321","Console","1","500 K"')]):
            self.assertTrue(workbench._win_wechat_running())

    def test_u1_choose_material_dir_cancel_and_update_and_u3_key_hint(self):
        picked_values = [None, "", str(self.root / "新素材目录")]
        picker = mock.Mock(side_effect=lambda _cur: picked_values.pop(0))
        app = self._make_app(directory_picker=picker)
        req, _, tok = self._pair(app)
        before_dir = str(app.material_dir())

        # 1) 用户在系统选择框点取消（返回 None 或空字符串）：保持原目录不变
        for _ in range(2):
            st_c, body_c = req("/api/material-dir/choose", {})
            self.assertEqual(st_c, 200)
            self.assertTrue(body_c["cancelled"])
            self.assertEqual(body_c["materialDir"], before_dir)
            self.assertEqual(str(app.material_dir()), before_dir)

        # 2) 用户选中新目录：更新并保存
        new_dir = self.root / "新素材目录"
        new_dir.mkdir(parents=True, exist_ok=True)
        st_ok, body_ok = req("/api/material-dir/choose", {})
        self.assertEqual(st_ok, 200)
        self.assertFalse(body_ok["cancelled"])
        self.assertEqual(body_ok["materialDir"], str(new_dir.resolve()))
        self.assertEqual(str(app.material_dir()), str(new_dir.resolve()))

        # 3) 选中私有目录被拒绝 (400)
        app_priv = self._make_app(directory_picker=lambda _cur: str(self.state_dir))
        req_p, _, _ = self._pair(app_priv)
        self.assertEqual(req_p("/api/material-dir/choose", {})[0], 400)
        self.assertEqual(str(app_priv.material_dir()), str(new_dir.resolve()))

        # 4) 未设置个人密钥且无局域网代调时，提示文案引导在顶栏粘贴密钥，不再提团队密钥
        info, note = app.resolve_deepseek_key()
        self.assertIsNone(info)
        self.assertNotIn("团队密钥", note)
        self.assertIn("DeepSeek 密钥", note)

    def test_u4_process_subdir_compat_and_u5_no_speech_skipped(self):
        from wxc import media, paths, transcribe
        from wxc.manifest import DRAFT_MANDARIN, PROCESS_DIR, RAW_INFO, RAW_TXT, REVIEW_NOTES, Manifest

        app = self._make_app(
            deepseek_key_fetcher=lambda: ({"api_key": "sk-u4-u5-test-1234", "model": "deepseek-flash", "base_url": "https://api.deepseek.com"}, ""),
            deepseek_requester=lambda *_a: (200, {"choices": [{"message": {"content": "【成品稿】\n正常成品稿。\n\n【需人工核对】\n[00:00:08] 校名核对"}}]}),
        )
        req, _, tok = self._pair(app)
        owner = workbench.hashed(tok)
        job = workbench.Search(owner, (["升学"], "2026-11-01", "2026-11-27", 10, "forward"))
        job.result = {
            "搜索关键词": ["升学"],
            "抓取时间": "2026-11-27T10:00:00+08:00",
            "提醒": "找到 3 条",
            "作品": {
                "w_new": {"作品ID": "w_new", "博主": "甲", "封面标题": "新目录作品", "发布日期": "2026-11-27", "时长秒": 60, "命中关键词": ["升学"], "数据": {"转发": 10}},
                "w_old": {"作品ID": "w_old", "博主": "乙", "封面标题": "老目录作品", "发布日期": "2026-11-26", "时长秒": 60, "命中关键词": ["升学"], "数据": {"转发": 20}},
                "w_bgm": {"作品ID": "w_bgm", "博主": "丙", "封面标题": "纯音乐无语音", "发布日期": "2026-11-25", "时长秒": 8, "命中关键词": ["升学"], "数据": {"转发": 5}},
            },
        }
        job.done.set()
        app.jobs[job.id] = job
        ctx = app.prepare_job_context(owner, job.id)
        rf = ctx["radar_folder"]

        sub_new = rf / radar.radar_folder_name(job.result["作品"]["w_new"])
        sub_old = rf / radar.radar_folder_name(job.result["作品"]["w_old"])
        sub_bgm = rf / radar.radar_folder_name(job.result["作品"]["w_bgm"])
        for d in (sub_new, sub_old, sub_bgm):
            d.mkdir(parents=True, exist_ok=True)
            (d / "v.mp4").write_bytes(b"mp4")

        # 老目录作品：过程文件放在老位置，且已有 脚本文案.txt 不应被覆盖
        (sub_old / RAW_TXT).write_text("老位置原始识别稿\n", encoding="utf-8")
        (sub_old / RAW_INFO).write_text(json.dumps({"视频": "v.mp4", "初步判断": "普通话"}, ensure_ascii=False), encoding="utf-8")
        (sub_old / DRAFT_MANDARIN).write_text("老素材手工成品稿\n", encoding="utf-8")

        with transcribe.editing(rf) as m:
            for wid, sub in (("w_new", sub_new), ("w_old", sub_old), ("w_bgm", sub_bgm)):
                m.works[wid]["文件夹"] = sub.name
                m.works[wid]["下载"] = {"状态": "已完成", "MP4": f"{sub.name}/v.mp4", "文件存在": True}
            m.refresh_files()
            # 刷新后老位置已转写与已完成文稿均应被认出
            self.assertEqual(m.works["w_old"]["转写"]["状态"], "已识别")
            self.assertEqual(m.works["w_old"]["转写"]["文稿状态"], "已完成")

        def fake_transcribe_one(mp4_path, *_args, **_kwargs):
            if mp4_path.parent == sub_bgm:
                raise transcribe.NoSpeechError("没有识别出文字（可能是纯音乐或没人说话）")
            info_path = Manifest.load(rf).folder / sub_new.name / PROCESS_DIR / RAW_INFO
            info_path.parent.mkdir(parents=True, exist_ok=True)
            txt_path = info_path.parent / RAW_TXT
            srt_path = info_path.parent / "原始识别稿.srt"
            txt_path.write_text("新位置原始识别稿\n", encoding="utf-8")
            srt_path.write_text("1\n00:00:01,000 --> 00:00:03,000\n新位置\n", encoding="utf-8")
            info = {"视频": "v.mp4", "初步判断": "普通话", "判断依据": "测试"}
            info_path.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            return info, {RAW_TXT: txt_path, "原始识别稿.srt": srt_path}

        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(paths, "find_tool", return_value=(self.fake_ff, "test")), \
                mock.patch.object(paths, "find_sensevoice", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}), \
                mock.patch.object(transcribe, "pick_engine", return_value={"python": Path(sys.executable), "model": Path("/m"), "vad": Path("/v")}), \
                mock.patch.object(transcribe, "transcribe_one", side_effect=fake_transcribe_one):
            _, pl = req("/api/tasks/plan", {"jobId": job.id, "ids": ["w_new", "w_old", "w_bgm"], "mode": "script", "draftLang": "mandarin"})
            _, st = req("/api/tasks/start", {"ticket": pl["ticket"], "agreed": False})
            self.assertTrue(app.batch_jobs[st["batchId"]].done.wait(5))

        # U4: 新过程文件在 识别过程/，成品稿在视频根目录；老位置成品稿不覆盖
        self.assertTrue((sub_new / PROCESS_DIR / RAW_TXT).is_file())
        self.assertTrue((sub_new / PROCESS_DIR / REVIEW_NOTES).is_file())
        self.assertTrue((sub_new / DRAFT_MANDARIN).is_file())
        self.assertFalse((sub_new / RAW_TXT).exists())
        self.assertFalse((sub_new / REVIEW_NOTES).exists())
        self.assertEqual((sub_old / DRAFT_MANDARIN).read_text(encoding="utf-8"), "老素材手工成品稿\n")

        tasks_res = {t["workId"]: t for t in req("/api/tasks")[1]["tasks"]}
        self.assertEqual(tasks_res["w_new"]["step"], "done")
        self.assertIn(f"/{PROCESS_DIR}/{REVIEW_NOTES}", tasks_res["w_new"]["files"]["需人工核对"])
        # 核对文件可通过 /api/files/open 直接打开
        self.assertEqual(req("/api/files/open", {"path": tasks_res["w_new"]["files"]["需人工核对"]})[0], 200)
        self.assertEqual(self.opened_files[-1][0].name, REVIEW_NOTES)
        self.assertEqual(self.opened_files[-1][0].parent.name, PROCESS_DIR)

        with transcribe.editing(rf) as manifest:
            manifest.refresh_files()
            self.assertEqual(manifest.works["w_new"]["转写"]["状态"], "已识别")
        self.assertEqual(transcribe.pending_drafts(sub_old)["已识别视频"], 1)

        # U5: 纯音乐无语音视频标记为 skipped，不进失败计数、无失败原因
        self.assertEqual(tasks_res["w_bgm"]["step"], "skipped")
        self.assertEqual(tasks_res["w_bgm"]["errorCode"], "no_speech")
        self.assertEqual(tasks_res["w_bgm"]["progress"], 100)
        self.assertEqual(tasks_res["w_bgm"]["error"], "")
        self.assertIn("没有人声", tasks_res["w_bgm"]["note"])

    def test_u6_restart_waits_all_processes_plus_settle_and_clear_wechat_web_cache(self):
        # 1) restart_wechat_app 必须等所有进程（含 WeChatAppEx）退出并再等 settle_seconds 才调用 open
        alive_checks = [True, True, True, False]
        sleep_calls = []

        def fake_alive():
            return alive_checks.pop(0) if alive_checks else False

        fake_run = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))
        with mock.patch.object(workbench.sys, "platform", "darwin"), \
                mock.patch.object(workbench.subprocess, "run", fake_run), \
                mock.patch.object(workbench.time, "sleep", side_effect=lambda s: sleep_calls.append(s)):
            order = []
            fake_run.side_effect = lambda cmd, **kw: (order.append(cmd[0]),
                                                      SimpleNamespace(returncode=0, stdout="", stderr=""))[1]

            def fake_cleaner():
                order.append("清缓存")
                return {"ok": True, "movedCount": 2, "message": "已挪走"}

            res = workbench.restart_wechat_app(settle_seconds=5, process_alive_fn=fake_alive,
                                               cache_cleaner=fake_cleaner)
        self.assertTrue(res["ok"])
        # 微信退干净后先清视频号网页缓存，再打开微信
        self.assertLess(order.index("清缓存"), order.index("/usr/bin/open"))
        self.assertIn("已自动清理视频号网页缓存", res["message"])
        # 退出后 5 秒等待被拆成多次 sleep 累计 >= 5.0 秒（且在 open 之前）
        self.assertGreaterEqual(sum(sleep_calls), 5.0)
        cmds = [c.args[0] for c in fake_run.call_args_list]
        self.assertTrue(any("osascript" in str(c) for c in cmds))
        self.assertTrue(any("/usr/bin/open" in str(c) for c in cmds))

        # 2) clear_wechat_web_cache：微信还在运行时不动缓存；退出后仅挪走 multitab_*/Cache 到备份目录
        fake_home = self.root / "fake-home"
        profiles = fake_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/radium/web/profiles"
        cache1 = profiles / "multitab_1001" / "Cache"
        cache2 = profiles / "multitab_1002" / "Cache"
        chat_keep = fake_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/msg_keep.txt"
        for c in (cache1, cache2):
            c.mkdir(parents=True, exist_ok=True)
            (c / "index.dat").write_bytes(b"stale-cache")
        chat_keep.parent.mkdir(parents=True, exist_ok=True)
        chat_keep.write_text("聊天记录不动", encoding="utf-8")
        backup_root = self.root / "wx-backup"

        with mock.patch.object(workbench.sys, "platform", "darwin"):
            still_running = workbench.clear_wechat_web_cache(
                home_dir=fake_home, backup_root=backup_root, wechat_running_checker=lambda: True,
            )
            self.assertFalse(still_running["ok"])
            self.assertTrue(still_running["wechatRunning"])
            self.assertTrue(cache1.is_dir())
            self.assertTrue(cache2.is_dir())

            cleared = workbench.clear_wechat_web_cache(
                home_dir=fake_home, backup_root=backup_root, wechat_running_checker=lambda: False,
            )
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["movedCount"], 2)
        self.assertFalse(cache1.exists())
        self.assertFalse(cache2.exists())
        self.assertTrue(chat_keep.is_file())
        bdir = Path(cleared["backupDir"])
        self.assertTrue((bdir / "multitab_1001__Cache" / "index.dat").is_file())
        self.assertTrue((bdir / "multitab_1002__Cache" / "index.dat").is_file())

        # 3) HTTP 接口必须带 agreed=True；等待面板刚打开就允许清理，不再等 30 秒
        app = self._make_app(wechat_cache_cleaner=lambda: {"ok": True, "movedCount": 1, "message": "已挪走"})
        req, _, token = self._pair(app)
        self.assertEqual(req("/api/search/clear-wechat-cache", {})[0], 403)
        self.assertEqual(req("/api/search/clear-wechat-cache", {"agreed": True})[0], 404)
        job = workbench.Search(workbench.hashed(token), (["词"], "2026-11-01", "2026-11-27", 10, "forward"))
        app.jobs[job.id] = job
        job.phase = "waiting_wechat"
        job.wechat_wait_started = time.monotonic()
        consent = {"agreed": True, "id": job.id}
        st_now, body_now = req("/api/search/clear-wechat-cache", consent)
        self.assertEqual(st_now, 200)
        self.assertTrue(body_now["ok"])
        self.assertGreater(job.lease, time.monotonic() + workbench.WECHAT_QUIT_TIMEOUT_SECONDS)

        # 4) 方案 A：Mac 检测到 finderSearch 缺失（旧脚本缓存）超过 15 秒后，提前亮出清理按钮且不中断等待，清完后继续通过
        job_cache = workbench.Search(workbench.hashed(token), (["词"], "2026-11-01", "2026-11-27", 10, "forward"))
        app.jobs[job_cache.id] = job_cache
        api_cache = mock.Mock()
        api_cache.channels_connected.return_value = True
        ticks_cache = iter([0.0, 0.0, 0.0, 16.0, 16.0, 17.0, 17.0])
        probe_seq = [
            {"可用": False, "状态码": "scene19_unavailable", "可清缓存修复": True, "说明": "入口缺失", "建议操作": "清缓存"},
            {"可用": False, "状态码": "scene19_unavailable", "可清缓存修复": True, "说明": "入口缺失", "建议操作": "清缓存"},
            {"可用": True, "状态码": "ok"},
        ]
        snapshots_seen = []

        def _cache_probe(_api):
            res = probe_seq.pop(0)
            return res

        def _cache_checkpoint(_delay=0):
            if job_cache.cache_clear_suggested:
                snapshots_seen.append(job_cache.snapshot())

        with mock.patch.object(workbench.sys, "platform", "darwin"), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(workbench.time, "monotonic", side_effect=lambda: next(ticks_cache, 17.0)), \
                mock.patch.object(workbench.radar, "probe", side_effect=_cache_probe), \
                mock.patch.object(job_cache, "checkpoint", side_effect=_cache_checkpoint):
            job_cache._wait_for_wechat_and_probe(api_cache, {"pid": 99})
        self.assertTrue(job_cache.cache_clear_suggested)
        self.assertTrue(snapshots_seen)
        self.assertNotIn("canClearWechatCache", snapshots_seen[0])
        self.assertTrue(snapshots_seen[0]["cacheClearSuggested"])
        self.assertIn("清理微信网页缓存", job_cache.wechat_notice)
        # 未满 30 秒但已建议清缓存时，清理接口放行
        job_cache.wechat_wait_started = time.monotonic() - 16
        job_cache.lease = time.monotonic() + 10
        st_early, body_early = req("/api/search/clear-wechat-cache", {"agreed": True, "id": job_cache.id})
        self.assertEqual(st_early, 200)
        self.assertTrue(body_early["ok"])

        # 5) 探活请求每次带不同的 next_marker 绕过下载器内存缓存
        fake_api = workbench.Api()
        seen_markers = []
        with mock.patch.object(fake_api, "require_channels"), \
                mock.patch.object(fake_api, "get", side_effect=lambda path, **kw: (seen_markers.append(kw.get("next_marker")), {"data": {"wxc_shim": 1}})[1]):
            fake_api.probe_radar()
            fake_api.probe_radar()
        self.assertEqual(len(seen_markers), 2)
        self.assertTrue(all(isinstance(m, str) and m for m in seen_markers))
        self.assertNotEqual(seen_markers[0], seen_markers[1])

    def test_check_environment_passes_devnull_stdin(self):
        """后台启动无标准输入时，check_environment 传 stdin=DEVNULL 不报 Bad file descriptor。"""
        seen_stdin = []
        fake_tools = {"downloader": {"找到": True, "可执行": True}, "ffmpeg": {"找到": True, "可执行": True}}
        fake_env = {
            "下载器": {"匹配": True},
            "Excel组件": True,
            "专用证书已生成": True,
            "专用证书已信任": True,
            "专用证书私钥存在": True,
            "关键词搜索脚本": {"状态": "已安装"},
            "上网设置备份": "无",
            "当前已指向采集代理": False,
        }

        def fake_run(cmd, **kwargs):
            seen_stdin.append(kwargs.get("stdin"))
            payload = fake_tools if "tools" in cmd else fake_env
            return SimpleNamespace(stdout=json.dumps(payload).encode("utf-8"), stderr=b"", returncode=0)

        with mock.patch.object(workbench.subprocess, "run", side_effect=fake_run):
            report = workbench.check_environment()
        self.assertTrue(report["ready"])
        self.assertEqual(seen_stdin, [subprocess.DEVNULL, subprocess.DEVNULL])

    def test_install_certificate_uses_config_file_without_addext(self):
        """生成本机通行证时不用 -addext（老版 macOS LibreSSL 不支持），改用 -config + -extensions。"""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            captured = {}

            def fake_run(cmd, **kwargs):
                if cmd and cmd[0] == "openssl":
                    captured["cmd"] = list(cmd)
                    captured["stdin"] = kwargs.get("stdin")
                    cfg_idx = cmd.index("-config")
                    captured["cnf"] = Path(cmd[cfg_idx + 1]).read_text(encoding="utf-8")
                    Path(cmd[cmd.index("-keyout") + 1]).write_text("KEY", encoding="utf-8")
                    Path(cmd[cmd.index("-out") + 1]).write_text("CERT", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with mock.patch.object(service, "ensure_runtime", return_value=runtime), \
                    mock.patch.object(service.shutil, "which", return_value="/usr/bin/openssl"), \
                    mock.patch.object(service.subprocess, "run", side_effect=fake_run), \
                    mock.patch.object(service, "IS_WINDOWS", False), \
                    mock.patch.object(service, "IS_MACOS", True), \
                    mock.patch.object(service, "IS_LINUX", False):
                res = service.install_certificate()
        self.assertTrue(res["新生成"])
        self.assertNotIn("-addext", captured["cmd"])
        self.assertIn("-config", captured["cmd"])
        self.assertIn("-extensions", captured["cmd"])
        self.assertEqual(captured["stdin"], subprocess.DEVNULL)
        self.assertIn(f"CN = {service.CERT_NAME}", captured["cnf"])
        self.assertIn("basicConstraints = critical,CA:TRUE", captured["cnf"])
        self.assertIn("keyUsage = critical,keyCertSign,cRLSign", captured["cnf"])

    def test_read_material_file_endpoint_and_security(self):
        app = self._make_app()
        req, _, _ = self._pair(app)
        mat = app.material_dir()
        draft = mat / "测试批次" / "1_视频" / "脚本文案.txt"
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text("普通话口播稿第一段。\n第二段内容。", encoding="utf-8")
        mp4 = mat / "测试批次" / "1_视频" / "video.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")

        st, body = req("/api/files/read", {"path": "测试批次/1_视频/脚本文案.txt"})
        self.assertEqual(st, 200)
        self.assertTrue(body["ok"])
        self.assertIn("普通话口播稿第一段", body["content"])

        st_bad_ext, _ = req("/api/files/read", {"path": "测试批次/1_视频/video.mp4"})
        self.assertEqual(st_bad_ext, 403)
        st_escape, _ = req("/api/files/read", {"path": "../secret.txt"})
        self.assertEqual(st_escape, 403)
        st_missing, _ = req("/api/files/read", {"path": "测试批次/1_视频/不存在.txt"})
        self.assertEqual(st_missing, 404)


class C2Block5BundledAsrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.runtime_dir = self.root / "runtime"
        self.runtime_dir.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {
            "WX_CHANNELS_RUNTIME": str(self.runtime_dir),
            "WXC_SENSEVOICE_DIR": "",
        }))

    def test_three_platforms_bundle_asr_ffmpeg_models_and_missing_cache_marks_pending(self):
        from settings import PYTHON_ASSETS, load_config
        from wxc import setup_tools

        site_mod = SiteAndToolsTests().load_site()
        config = load_config()
        cache_dir = self.root / "cache"
        patched = SiteAndToolsTests()._make_full_cache(cache_dir, site_mod, setup_tools)
        with mock.patch.object(site_mod, "PYTHON_ASSETS", patched["python"]), \
                mock.patch.object(site_mod, "PREBUNDLED_WHEELS", patched["wheels"]), \
                mock.patch.object(site_mod, "PLATFORM_ASR_WHEELS", patched["asr_wheels"]), \
                mock.patch.object(site_mod, "WINDOWS_CERT_WHEELS", patched["cert_wheels"]), \
                mock.patch.object(site_mod, "FFMPEG_ASSETS", patched["ffmpeg"]), \
                mock.patch.object(setup_tools, "SENSEVOICE_FILES", patched["sv_files"]), \
                mock.patch.object(setup_tools, "VAD_FILE", patched["vad"]), \
                mock.patch.object(setup_tools, "DOWNLOADER_ASSETS", patched["downloader"]):
            with mock.patch.object(site_mod, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                listener = site_mod.create_site(
                    config, "https://company-mac.local:8765", "127.0.0.1", mock.Mock(),
                    cache_dir=cache_dir, verify_checksum=True,
                )
            html = listener.download_page.decode("utf-8")
            self.assertIn("文件大小", html)
            self.assertEqual(len(listener.packages), 3)
            for plat in ("mac-arm64", "mac-x86_64", "windows"):
                top = f"视频号选题工作台助手-{plat}"
                _, _, site_rel = PYTHON_ASSETS[plat]
                ff_bin = "ffmpeg.exe" if plat == "windows" else "ffmpeg"
                data = listener.packages[f"/packages/workbench-{plat}.zip"]
                with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn(f"{top}/runtime/bin/{ff_bin}", names)
                    cert_file = f"{top}/runtime/cert-tools/cryptography/__init__.py"
                    self.assertEqual(cert_file in names, plat == "windows")
                    if plat == "windows":
                        manifest = json.loads(zf.read(f"{top}/runtime/update-manifest.json"))
                        entry = next(row for row in manifest["files"] if row["path"] == "runtime/cert-tools/cryptography/__init__.py")
                        self.assertFalse(entry["requires_full_package"])
                    self.assertIn(f"{top}/runtime/python/{site_rel}/sherpa_onnx/__init__.py", names)
                    self.assertIn(f"{top}/runtime/python/{site_rel}/sherpa_onnx_core/__init__.py", names)
                    self.assertIn(f"{top}/runtime/python/{site_rel}/numpy/__init__.py", names)
                    self.assertIn(f"{top}/runtime/asr-models/{setup_tools.SENSEVOICE_MODEL_NAME}/model.int8.onnx", names)
                    self.assertIn(f"{top}/runtime/asr-models/{setup_tools.SENSEVOICE_MODEL_NAME}/tokens.txt", names)
                    self.assertIn(f"{top}/runtime/asr-models/{setup_tools.VAD_FILE[0]}", names)
                    manifest = json.loads(zf.read(f"{top}/runtime/asr-manifest.json").decode("utf-8"))
                    self.assertEqual(manifest["platform"], plat)
                    self.assertEqual(
                        manifest["ffmpeg_sha256"],
                        hashlib.sha256(zf.read(f"{top}/runtime/bin/{ff_bin}")).hexdigest(),
                    )
                    self.assertIn(f"PLATFORM = '{plat}'", zf.read(f"{top}/runtime/python/{site_rel}/sherpa_onnx/__init__.py").decode("utf-8"))
                    cfg = json.loads(zf.read(f"{top}/维护用/源码/helper/config.json").decode("utf-8"))
                    self.assertNotIn("deepseek_key_file", cfg)
                    self.assertNotIn("lan_polish_token", cfg)

            # 破坏 mac-arm64 的 FFmpeg 缓存后，仅 mac-arm64 标「待准备」，其余平台仍正常提供
            bad_ff = patched["ffmpeg"]["mac-arm64"][0]
            (cache_dir / "ffmpeg" / bad_ff).write_bytes(b"corrupt-ffmpeg-wheel")
            with mock.patch.object(site_mod, "ThreadingHTTPServer", return_value=SimpleNamespace(socket=object())):
                partial = site_mod.create_site(
                    config, "https://company-mac.local:8765", "127.0.0.1", mock.Mock(),
                    cache_dir=cache_dir, verify_checksum=True,
                )
            self.assertNotIn("/packages/workbench-mac-arm64.zip", partial.packages)
            self.assertIn("/packages/workbench-mac-x86_64.zip", partial.packages)
            self.assertIn("待准备", partial.download_page.decode("utf-8"))

    def test_bundled_integrity_detects_corruption_and_repair_falls_back_lan_to_upstream_with_cancel(self):
        from wxc import paths, setup_tools

        # 1) 启动包内置 ffmpeg 与模型指纹一致时优先发现；篡改后拒绝使用（触发补装）
        fake_rt = self.root / "pkg" / "runtime"
        (fake_rt / "bin").mkdir(parents=True)
        (fake_rt / "asr-models" / paths.SENSEVOICE_MODEL_NAME).mkdir(parents=True)
        ff_exe = fake_rt / "bin" / ("ffmpeg.exe" if paths.IS_WINDOWS else "ffmpeg")
        ff_exe.write_bytes(b"#!/bin/sh\necho ok\n")
        if not paths.IS_WINDOWS:
            ff_exe.chmod(0o755)
        model_file = fake_rt / "asr-models" / paths.SENSEVOICE_MODEL_NAME / "model.int8.onnx"
        tokens_file = fake_rt / "asr-models" / paths.SENSEVOICE_MODEL_NAME / "tokens.txt"
        vad_file = fake_rt / "asr-models" / "silero_vad.onnx"
        model_file.write_bytes(b"good-model")
        tokens_file.write_bytes(b"good-tokens")
        vad_file.write_bytes(b"good-vad")
        (fake_rt / "asr-manifest.json").write_text(json.dumps({
            "ffmpeg_sha256": hashlib.sha256(ff_exe.read_bytes()).hexdigest(),
            "sensevoice_files": {
                "model.int8.onnx": hashlib.sha256(model_file.read_bytes()).hexdigest(),
                "tokens.txt": hashlib.sha256(tokens_file.read_bytes()).hexdigest(),
            },
            "vad_sha256": hashlib.sha256(vad_file.read_bytes()).hexdigest(),
        }), encoding="utf-8")

        with mock.patch.object(paths, "_bundled_runtime_dir", return_value=fake_rt), \
                mock.patch.object(paths, "_has_sherpa_onnx", return_value=True):
            found_ff, src_ff = paths.find_tool("ffmpeg")
            self.assertEqual(found_ff, ff_exe)
            self.assertEqual(src_ff, "启动包内置")
            found_sv = paths.find_sensevoice()
            self.assertIsNotNone(found_sv)
            self.assertEqual(found_sv["source"], "启动包内置")

            # 篡改 ffmpeg 与 model.int8.onnx 后，不再认出损坏的内置文件
            ff_exe.write_bytes(b"corrupted-ff")
            model_file.write_bytes(b"corrupted-model")
            with mock.patch.object(paths, "saved_tools", return_value={}), \
                    mock.patch.object(paths, "_search_roots", return_value=[self.root / "empty"]), \
                    mock.patch.object(paths.shutil, "which", return_value=None):
                self.assertIsNone(paths.find_tool("ffmpeg")[0])
                self.assertIsNone(paths.find_sensevoice())

        # 2) install_ffmpeg_from_wheel：局域网失败自动回退 PyPI，指纹不对拒装，取消立即停
        good_whl = io.BytesIO()
        with zipfile.ZipFile(good_whl, "w") as zf:
            zf.writestr("imageio_ffmpeg/binaries/ffmpeg-osx", b"#!/bin/sh\necho repaired\n")
        good_bytes = good_whl.getvalue()
        good_sha = hashlib.sha256(good_bytes).hexdigest()
        fake_assets = {
            "mac-arm64": ("ff.whl", "https://files.pythonhosted.org/ff.whl", good_sha),
            "mac-x86_64": ("ff.whl", "https://files.pythonhosted.org/ff.whl", good_sha),
            "windows": ("ff.whl", "https://files.pythonhosted.org/ff.whl", good_sha),
        }
        tried_urls = []

        def fake_dl_fallback(full, temp, *, on_progress=None, cancel=None, timeout=60, source_label=""):
            tried_urls.append(full)
            if "company-mac.local" in full:
                raise OSError("LAN unreachable")
            Path(temp).write_bytes(good_bytes)
            if on_progress:
                on_progress({"phase": "downloading", "percent": 100, "source": source_label})

        with mock.patch.object(setup_tools, "_download", side_effect=fake_dl_fallback), \
                mock.patch.object(setup_tools, "find_tool", return_value=(None, "未找到")):
            res = setup_tools.install_ffmpeg_from_wheel(
                asset_base_url="http://company-mac.local:8765",
                ffmpeg_assets=fake_assets,
            )
        self.assertEqual(res["FFmpeg"], "已安装")
        self.assertTrue(any("company-mac.local:8765/assets/ffmpeg/ff.whl" in u for u in tried_urls))
        self.assertTrue(any("files.pythonhosted.org/ff.whl" in u for u in tried_urls))

        # 指纹不对拒装
        with mock.patch.object(setup_tools, "_download", side_effect=lambda full, temp, **kw: Path(temp).write_bytes(b"bad")), \
                mock.patch.object(setup_tools, "find_tool", return_value=(None, "未找到")):
            with self.assertRaises(setup_tools.UserError):
                setup_tools.install_ffmpeg_from_wheel(
                    asset_base_url="http://company-mac.local:8765",
                    ffmpeg_assets=fake_assets,
                )

        # 取消能停（AsrRepairJob 接口闭环）
        app = workbench.Workbench(
            self.root / "state", confirm=mock.Mock(return_value=True),
            default_material_root=self.root / "mat", async_version_check=False,
        )
        cancel_ev = threading.Event()
        cancel_ev.set()
        with mock.patch.object(setup_tools, "find_tool", return_value=(None, "未找到")):
            with self.assertRaises(setup_tools.UserError) as ctx_c:
                setup_tools.install_ffmpeg_from_wheel(
                    asset_base_url="http://company-mac.local:8765",
                    ffmpeg_assets=fake_assets,
                    cancel=cancel_ev,
                )
        self.assertIn("取消", str(ctx_c.exception))

        # 正常补装任务接口 (/api/asr/repair/start -> progress -> done)：即使 asr_tools_status 含 Path 对象也不能 500
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def req(path, token="", data=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{'POST' if data is not None else 'GET'} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            return int(meta.split()[1]), json.loads(resp)

        req("/api/pair/request", data={})
        tok = req("/api/pair", data={"code": app.pair_request["code"]})[1]["token"]
        status_calls = [0]

        def fake_asr_status():
            status_calls[0] += 1
            if status_calls[0] == 1:
                return {"ready": False, "missing": ["FFmpeg"], "ffmpeg": None, "sensevoice": None}
            return {
                "ready": True, "missing": [],
                "ffmpeg": Path("/fake/runtime/bin/ffmpeg"),
                "sensevoice": {"python": Path("/fake/py"), "model": Path("/fake/m"), "vad": Path("/fake/v")},
            }

        with mock.patch.object(workbench.tasks, "asr_tools_status", side_effect=fake_asr_status), \
                mock.patch.object(setup_tools, "install_ffmpeg_from_wheel", return_value={"FFmpeg": "已安装"}):
            st_r, body_r = req("/api/asr/repair/start", token=tok, data={})
            self.assertEqual(st_r, 200)
            self.assertTrue(app.asr_repairs[body_r["id"]].done.wait(5))
            st_p, body_p = req("/api/asr/repair/progress", token=tok, data={"id": body_r["id"]})
            self.assertEqual(st_p, 200)
            self.assertTrue(body_p["done"])
            self.assertEqual(body_p["error"], "")
            self.assertEqual(body_p["report"], {"ready": True, "missing": [], "notice": ""})

        # 3) 转写组件实际在新子进程加载报错时，_has_sherpa_onnx 必须返回 False（不受当前进程模块缓存干扰）
        with mock.patch.object(paths.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="", stderr="OSError: corrupt dylib")):
            self.assertFalse(paths._has_sherpa_onnx())

        # 3b) _install_pinned_asr_wheels 使用 ZIP 正常解包 .whl（不再误当 tar 解压）
        fake_asr_whls = {}
        whl_bytes_map = {}
        for mod_name, fn in (("sherpa_onnx", "sherpa_onnx-2.0.3.whl"), ("sherpa_onnx_core", "sherpa_onnx_core-2.0.3.whl"), ("numpy", "numpy-2.5.5.whl")):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(f"{mod_name}/__init__.py", f"OK = '{mod_name}'\n")
            raw_b = buf.getvalue()
            whl_bytes_map[fn] = raw_b
            fake_asr_whls.setdefault("mac-arm64", []).append((fn, f"https://files.pythonhosted.org/{fn}", hashlib.sha256(raw_b).hexdigest()))
            fake_asr_whls.setdefault("mac-x86_64", []).append((fn, f"https://files.pythonhosted.org/{fn}", hashlib.sha256(raw_b).hexdigest()))
            fake_asr_whls.setdefault("windows", []).append((fn, f"https://files.pythonhosted.org/{fn}", hashlib.sha256(raw_b).hexdigest()))

        def fake_whl_dl(full, temp, **kw):
            for fn, raw_b in whl_bytes_map.items():
                if full.endswith(fn):
                    Path(temp).write_bytes(raw_b)
                    return
            raise OSError("unexpected url")

        with mock.patch.object(setup_tools, "_download", side_effect=fake_whl_dl):
            ok_whl = setup_tools._install_pinned_asr_wheels(fake_asr_whls)
        self.assertTrue(ok_whl)
        self.assertTrue((paths.repaired_asr_libs_dir() / "sherpa_onnx" / "__init__.py").is_file())
        self.assertTrue((paths.repaired_asr_libs_dir() / "numpy" / "__init__.py").is_file())

        # 4) 局域网模型包损坏时，整包指纹校验拒绝并切换上游，通过后再解压；且损坏的转写组件走锁定 wheel 补装
        good_tar_buf = io.BytesIO()
        with tarfile.open(fileobj=good_tar_buf, mode="w:bz2") as tf:
            for fname, body_bytes in (("model.int8.onnx", b"m-ok"), ("tokens.txt", b"t-ok")):
                info = tarfile.TarInfo(f"{setup_tools.SENSEVOICE_MODEL_NAME}/{fname}")
                info.size = len(body_bytes)
                tf.addfile(info, io.BytesIO(body_bytes))
        good_tar_bytes = good_tar_buf.getvalue()
        good_tar_sha = hashlib.sha256(good_tar_bytes).hexdigest()
        good_vad_bytes = b"vad-ok"
        good_vad_sha = hashlib.sha256(good_vad_bytes).hexdigest()
        sv_tried = []

        def fake_sv_dl(full, temp, *, on_progress=None, cancel=None, timeout=60, source_label=""):
            sv_tried.append(full)
            if "company-mac.local" in full and setup_tools.SENSEVOICE_ARCHIVE in full:
                Path(temp).write_bytes(b"corrupt-lan-archive")
                return
            if setup_tools.SENSEVOICE_ARCHIVE in full:
                Path(temp).write_bytes(good_tar_bytes)
                return
            Path(temp).write_bytes(good_vad_bytes)

        with mock.patch.object(setup_tools, "SENSEVOICE_ARCHIVE_SHA256", good_tar_sha), \
                mock.patch.object(setup_tools, "SENSEVOICE_FILES", {
                    "model.int8.onnx": hashlib.sha256(b"m-ok").hexdigest(),
                    "tokens.txt": hashlib.sha256(b"t-ok").hexdigest(),
                }), \
                mock.patch.object(setup_tools, "VAD_FILE", ("silero_vad.onnx", good_vad_sha)), \
                mock.patch.object(setup_tools, "_download", side_effect=fake_sv_dl), \
                mock.patch.object(paths, "_has_sherpa_onnx", return_value=True), \
                mock.patch.object(setup_tools, "find_sensevoice", return_value={"python": Path(sys.executable)}):
            sv_res = setup_tools.install_sensevoice(force=True, asset_base_url="http://company-mac.local:8765")
        self.assertEqual(sv_res["SenseVoice"], "已安装")
        self.assertTrue(any("company-mac.local:8765/assets/asr/" in u for u in sv_tried))
        self.assertTrue(any("github.com/k2-fsa/sherpa-onnx" in u for u in sv_tried))

        # 5) 历史任务「重试」：缺原始识别稿且缺转写工具时返回 needsAsrRepair；已有原始识别稿时直接放行整理不拦去补装
        radar_dir = app.material_dir() / "选题雷达-测试-20261127"
        radar_dir.mkdir(parents=True, exist_ok=True)
        w1_meta = {"作品ID": "w1", "博主": "示例讲师", "封面标题": "测试", "发布日期": "2026-11-27"}
        (radar_dir / "雷达结果.json").write_text(json.dumps({"作品": {"w1": w1_meta}}, ensure_ascii=False), encoding="utf-8")
        app.task_store().upsert("w1", {"模式": "script", "成品稿语言": "mandarin", "步骤": "failed"}, radar_folder="选题雷达-测试-20261127")
        with mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": False, "missing": ["SenseVoice 语音识别模型"]}):
            st_rt, body_rt = req("/api/tasks/retry", token=tok, data={"workId": "w1", "radarFolder": "选题雷达-测试-20261127"})
        self.assertEqual(st_rt, 200)
        self.assertTrue(body_rt["needsAsrRepair"])
        self.assertFalse(body_rt["asrReady"])

        # 放入已验收视频与原始识别稿/识别信息后，即使 asr_tools_status 报未就绪，重试也不应被拦去补装
        w1_sub = radar_dir / radar.radar_folder_name(w1_meta)
        w1_sub.mkdir(parents=True, exist_ok=True)
        (w1_sub / "demo.mp4").write_bytes(b"mp4")
        (w1_sub / "原始识别稿.txt").write_text("已有原始识别稿内容\n", encoding="utf-8")
        (w1_sub / "识别信息.json").write_text(json.dumps({"初步判断": "普通话"}, ensure_ascii=False), encoding="utf-8")
        (radar_dir / "素材清单.json").write_text(json.dumps({
            "作品": {"w1": {"目录": w1_sub.name, "下载": {"MP4": f"{w1_sub.name}/demo.mp4"}}}
        }, ensure_ascii=False), encoding="utf-8")
        from wxc import media
        with mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}), \
                mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": False, "missing": ["SenseVoice 语音识别模型"]}):
            st_rt2, body_rt2 = req("/api/tasks/retry", token=tok, data={"workId": "w1", "radarFolder": "选题雷达-测试-20261127"})
            self.assertEqual(st_rt2, 200)
            self.assertNotIn("needsAsrRepair", body_rt2)
            self.assertIn("batchId", body_rt2)
            app.batch_jobs[body_rt2["batchId"]].done.wait(5)


class LargeDownloadTests(unittest.TestCase):
    def test_large_body_survives_slow_reader_longer_than_timeout(self):
        """启动包两百多 MB，同事 WiFi 慢时整个发送超过连接超时；分块发送不能在超时处被掐断。"""
        import socket
        from http.server import ThreadingHTTPServer
        import http_files

        body = os.urandom(4 * 1024 * 1024)

        class Handler(http_files.FileHandler):
            def setup(self):
                self.request.settimeout(1)
                super(http_files.FileHandler, self).setup()

            def do_GET(self):
                self.reply(200, body, "application/zip")

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            sock = socket.create_connection(server.server_address, timeout=10)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
            sock.sendall(b"GET /pkg.zip HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            received = bytearray()
            started = time.monotonic()
            while True:
                chunk = sock.recv(64 * 1024)
                if not chunk:
                    break
                received.extend(chunk)
                time.sleep(0.04)
            elapsed = time.monotonic() - started
            sock.close()
        finally:
            server.shutdown()
            server.server_close()
        self.assertGreater(elapsed, 1.5)  # 确实比连接超时慢
        self.assertTrue(received.endswith(body))


class TaskConsentModalTests(unittest.TestCase):
    def test_task_consent_always_shows_buttons_and_download_wording(self):
        html = (HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html").read_text(encoding="utf-8")
        start = html.index("  function askTaskNetworkConsent(message, onApprove) {")
        body = html[start:html.index("\n  }\n", start)]
        # 之前的下载进度弹窗会藏起按钮栏；同意弹窗必须把它放出来
        self.assertIn('$("consent-modal-foot").hidden = false;', body)
        self.assertIn("setConsentSteps(true);", body)
        self.assertIn('"② 下载视频"', html)


class ManualWechatQuitTests(unittest.TestCase):
    def test_cache_clear_button_only_after_restart_and_still_waiting(self):
        job = workbench.Search("owner", dict(INPUT), needs_wechat_restart=True)
        job.phase = "waiting_wechat"
        job.wechat_wait_started = time.monotonic()
        self.assertFalse(job.snapshot()["cacheClearAvailable"])
        job.wechat_restarted_at = time.monotonic() - 10
        self.assertFalse(job.snapshot()["cacheClearAvailable"])
        job.wechat_restarted_at = time.monotonic() - workbench.CACHE_CLEAR_AFTER_RESTART_SECONDS - 1
        self.assertTrue(job.snapshot()["cacheClearAvailable"])
        job.wechat_restarted_at = None
        job.cache_clear_suggested = True
        self.assertTrue(job.snapshot()["cacheClearAvailable"])
        html = (HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html").read_text(encoding="utf-8")
        guide = (HELPER.parents[2] / "维护用" / "文档" / "工作台排查手册.md").read_text(encoding="utf-8")
        self.assertIn("如果刚按过 ⌘Q，助手可能已经自动清过一次", html)
        self.assertIn("重开微信后 60 秒还没开始搜索", guide)
        self.assertIn("检测到旧缓存时", html)
        self.assertIn("不用等 1 分钟", html)
        self.assertIn("检测到旧缓存时会提前出现", guide)
        self.assertNotIn("等待连接超过 30 秒", guide)
        self.assertIn("只保留最近 1 份备份", guide)

    """等微信连接时用户自己按 ⌘Q：自动清缓存并重开微信，每次搜索只做一次。"""

    def _job(self):
        job = workbench.Search("owner", dict(INPUT), needs_wechat_restart=True)
        job.phase = "waiting_wechat"
        job.wechat_wait_started = time.monotonic()
        job.checkpoint = lambda *a, **kw: None
        return job

    def test_manual_quit_clears_cache_then_reopens_once(self):
        job = self._job()
        alive = iter([True, False, False, False])
        calls = []
        with mock.patch.object(workbench, "AUTO_FIX_AFTER_MANUAL_QUIT", True), \
                mock.patch.object(workbench, "MANUAL_QUIT_POLL_SECONDS", 0), \
                mock.patch.object(workbench.sys, "platform", "darwin"), \
                mock.patch.object(workbench, "_macos_wechat_processes_alive", lambda: next(alive, False)), \
                mock.patch.object(workbench, "_clear_cache_quietly",
                                  lambda *a: (calls.append("清缓存"), "已自动清理视频号网页缓存。")[1]), \
                mock.patch.object(workbench, "_open_wechat_mac", lambda: (calls.append("打开微信"), True)[1]):
            job._watch_manual_wechat_quit()   # 看到微信开着
            job._watch_manual_wechat_quit()   # 用户退出了
            job._watch_manual_wechat_quit()   # 不再重复
        self.assertEqual(calls, ["清缓存", "打开微信"])
        self.assertIn("微信已重新打开", job.wechat_notice)

    def test_watch_is_off_by_default_and_skips_when_wechat_never_seen(self):
        job = self._job()
        with mock.patch.object(workbench, "_open_wechat_mac") as opener, \
                mock.patch.object(workbench.sys, "platform", "darwin"):
            job._watch_manual_wechat_quit()   # 自动测试默认关闭
            with mock.patch.object(workbench, "AUTO_FIX_AFTER_MANUAL_QUIT", True), \
                    mock.patch.object(workbench, "MANUAL_QUIT_POLL_SECONDS", 0), \
                    mock.patch.object(workbench, "_macos_wechat_processes_alive", return_value=False):
                job._watch_manual_wechat_quit()   # 一开始就没开微信，不算“刚退出”
        opener.assert_not_called()

    def test_button_restart_in_progress_is_not_doubled(self):
        job = self._job()
        alive = iter([True, False])
        job.restart_lock.acquire()
        try:
            with mock.patch.object(workbench, "AUTO_FIX_AFTER_MANUAL_QUIT", True), \
                    mock.patch.object(workbench, "MANUAL_QUIT_POLL_SECONDS", 0), \
                    mock.patch.object(workbench.sys, "platform", "darwin"), \
                    mock.patch.object(workbench, "_macos_wechat_processes_alive", lambda: next(alive, False)), \
                    mock.patch.object(workbench, "_open_wechat_mac") as opener:
                job._watch_manual_wechat_quit()
                job._watch_manual_wechat_quit()
        finally:
            job.restart_lock.release()
        opener.assert_not_called()
        self.assertFalse(job._manual_quit_handled)

    def _cache_fixture(self, root):
        fake_home = root / "home"
        profiles = fake_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/radium/web/profiles"
        caches = [profiles / f"multitab_{index}" / "Cache" for index in (1001, 1002)]
        for cache in caches:
            cache.mkdir(parents=True)
            (cache / "index.dat").write_text(cache.parent.name, encoding="utf-8")
        chat = fake_home / "Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/chat.txt"
        chat.write_text("聊天记录不动", encoding="utf-8")
        return caches, chat, root / "backups", fake_home

    def test_cache_move_rechecks_wechat_and_prunes_only_after_complete_backup(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(workbench.sys, "platform", "darwin"):
            caches, chat, backup_root, fake_home = self._cache_fixture(Path(tmp))
            backup_root.mkdir()
            old_backup = backup_root / "wechat-cache-backup-20260101-000000"
            old_backup.mkdir()
            (old_backup / workbench.CACHE_BACKUP_MARKER).write_text(
                workbench.CACHE_BACKUP_MARKER_TEXT, encoding="utf-8",
            )
            manual_dated = backup_root / "wechat-cache-backup-20261127-175435"
            manual_dated.mkdir()
            (manual_dated / "手工备份.txt").write_text("不能碰", encoding="utf-8")
            manual_backup = backup_root / "wechat-cache-backup-notes"
            manual_backup.mkdir()
            (manual_backup / "手工记录.txt").write_text("不能碰", encoding="utf-8")
            unrelated = backup_root / "别的文件"
            unrelated.write_text("不能碰", encoding="utf-8")
            alive = iter([False, False, True])
            interrupted = workbench.clear_wechat_web_cache(
                home_dir=fake_home, backup_root=backup_root,
                wechat_running_checker=lambda: next(alive, True),
            )
            self.assertFalse(interrupted["ok"])
            self.assertEqual(interrupted["movedCount"], 1)
            self.assertIn("1 份", interrupted["message"])
            self.assertIn(interrupted["backupDir"], interrupted["message"])
            self.assertFalse(caches[0].exists())
            self.assertTrue(caches[1].is_dir())
            self.assertTrue(old_backup.is_dir())

            completed = workbench.clear_wechat_web_cache(
                home_dir=fake_home, backup_root=backup_root,
                wechat_running_checker=lambda: False,
            )
            self.assertTrue(completed["ok"])
            self.assertFalse(old_backup.exists())
            self.assertFalse(Path(interrupted["backupDir"]).exists())
            self.assertTrue(Path(completed["backupDir"]).is_dir())
            self.assertTrue((Path(completed["backupDir"]) / workbench.CACHE_BACKUP_MARKER).is_file())
            self.assertTrue((manual_dated / "手工备份.txt").is_file())
            self.assertTrue((manual_backup / "手工记录.txt").is_file())
            self.assertTrue(unrelated.is_file())
            self.assertTrue(chat.is_file())

    def test_cache_move_failure_stops_and_message_reaches_restart_notice(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(workbench.sys, "platform", "darwin"):
            caches, chat, backup_root, fake_home = self._cache_fixture(Path(tmp))
            real_move = workbench.shutil.move

            def fail_second(source, target):
                if "1002" in source:
                    raise OSError("模拟第二份失败")
                return real_move(source, target)

            with mock.patch.object(workbench.shutil, "move", side_effect=fail_second):
                failed = workbench.clear_wechat_web_cache(
                    home_dir=fake_home, backup_root=backup_root,
                    wechat_running_checker=lambda: False,
                )
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["movedCount"], 1)
            self.assertEqual(failed["failedItem"], str(caches[1]))
            self.assertTrue(caches[1].is_dir())
            self.assertIn("1 份", failed["message"])
            self.assertIn(failed["backupDir"], failed["message"])
            self.assertTrue(chat.is_file())
            note = workbench._clear_cache_quietly(lambda: failed, lambda: False)
            self.assertEqual(note, failed["message"])

    def test_button_restart_cancel_or_finish_during_cache_never_opens(self):
        for reason in ("cancel", "done"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                app = workbench.Workbench(tmp)
                job = self._job()
                app.jobs[job.id] = job

                def invalidate_job():
                    if reason == "cancel":
                        job.cancelled.set()
                    else:
                        job.phase = "done"
                        job.done.set()
                    return {"ok": True, "movedCount": 0, "message": ""}

                app.wechat_cache_cleaner = invalidate_job
                with mock.patch.object(workbench.sys, "platform", "darwin"), \
                        mock.patch.object(workbench, "_macos_wechat_processes_alive", return_value=False), \
                        mock.patch.object(workbench, "_open_wechat_mac") as opener:
                    outcome = app.restart_wechat("owner", {"id": job.id})
                self.assertFalse(outcome["ok"])
                opener.assert_not_called()
                self.assertIsNone(job.wechat_restarted_at)

    def test_button_restart_rechecks_after_final_process_check(self):
        for reason in ("cancel", "done"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                app = workbench.Workbench(tmp)
                job = self._job()
                app.jobs[job.id] = job
                app.wechat_cache_cleaner = lambda: {"ok": True, "movedCount": 0, "message": ""}
                checks = 0

                def invalidate_during_final_check():
                    nonlocal checks
                    checks += 1
                    if checks == 1:
                        return False
                    if reason == "cancel":
                        job.cancelled.set()
                    else:
                        job.phase = "done"
                        job.done.set()
                    return False

                with mock.patch.object(workbench.sys, "platform", "darwin"), \
                        mock.patch.object(workbench, "_macos_wechat_processes_alive", invalidate_during_final_check), \
                        mock.patch.object(workbench, "_open_wechat_mac") as opener:
                    outcome = app.restart_wechat("owner", {"id": job.id})
                self.assertFalse(outcome["ok"])
                opener.assert_not_called()
                self.assertIsNone(job.wechat_restarted_at)

    def test_manual_restart_cancel_during_cache_never_opens(self):
        job = self._job()
        alive = iter([True, False])

        def cancel_during_cache(*_args):
            job.cancelled.set()
            return ""

        with mock.patch.object(workbench, "AUTO_FIX_AFTER_MANUAL_QUIT", True), \
                mock.patch.object(workbench, "MANUAL_QUIT_POLL_SECONDS", 0), \
                mock.patch.object(workbench.sys, "platform", "darwin"), \
                mock.patch.object(workbench, "_macos_wechat_processes_alive", lambda: next(alive, False)), \
                mock.patch.object(workbench, "_clear_cache_quietly", side_effect=cancel_during_cache), \
                mock.patch.object(workbench, "_open_wechat_mac") as opener:
            job._watch_manual_wechat_quit()
            job._watch_manual_wechat_quit()
        opener.assert_not_called()
        self.assertIsNone(job.wechat_restarted_at)

    def test_button_cannot_interleave_with_manual_cache_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = workbench.Workbench(tmp)
            job = self._job()
            app.jobs[job.id] = job
            alive = iter([True, False, False])

            def button_during_auto(*_args):
                with self.assertRaises(workbench.RequestError) as error:
                    app.restart_wechat("owner", {"id": job.id})
                self.assertEqual(error.exception.status, 409)
                return ""

            with mock.patch.object(workbench, "AUTO_FIX_AFTER_MANUAL_QUIT", True), \
                    mock.patch.object(workbench, "MANUAL_QUIT_POLL_SECONDS", 0), \
                    mock.patch.object(workbench.sys, "platform", "darwin"), \
                    mock.patch.object(workbench, "_macos_wechat_processes_alive", lambda: next(alive, False)), \
                    mock.patch.object(workbench, "_clear_cache_quietly", side_effect=button_during_auto), \
                    mock.patch.object(workbench, "_open_wechat_mac", return_value=True) as opener:
                job._watch_manual_wechat_quit()
                job._watch_manual_wechat_quit()
            opener.assert_called_once_with()


class NoGuiGuardTests(unittest.TestCase):
    """测试期间不许真的打开文件、程序或浏览器。"""

    def test_open_material_file_without_opener_is_blocked(self):
        import no_gui_guard
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("x", encoding="utf-8")
            for platform in ("darwin", "linux"):
                for reveal in (False, True):
                    with self.subTest(platform=platform, reveal=reveal), \
                            mock.patch.object(tasks.sys, "platform", platform):
                        with self.assertRaisesRegex(no_gui_guard.GuiLaunchBlocked, no_gui_guard.MESSAGE):
                            tasks.open_material_file(root, "a.txt", reveal=reveal)

    def test_webbrowser_is_blocked(self):
        import webbrowser
        import no_gui_guard
        with self.assertRaises(no_gui_guard.GuiLaunchBlocked):
            webbrowser.open(LOCAL)

    def test_gui_command_classification(self):
        import no_gui_guard
        blocked = ["/usr/bin/open", "open", "OSASCRIPT", "xdg-open", "C:\\Windows\\explorer.exe", "explorer"]
        allowed = ["bash", "/usr/bin/xattr", sys.executable, "ffmpeg", "opener", "/tmp/open dir/sh"]
        for prog in blocked:
            self.assertTrue(no_gui_guard.is_gui_command([prog, "a.txt"]), prog)
        for prog in allowed:
            self.assertFalse(no_gui_guard.is_gui_command([prog, "-c", "pass"]), prog)
        self.assertTrue(no_gui_guard.is_gui_command("/usr/bin/open -R '/tmp/x y.txt'"))

    def test_non_gui_commands_still_run(self):
        subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=20)

    def test_production_open_command_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "a.txt"
            target.write_text("x", encoding="utf-8")
            with mock.patch.object(tasks.sys, "platform", "darwin"), \
                    mock.patch.object(tasks.subprocess, "run") as run:
                tasks.open_material_file(root, "a.txt")
                tasks.open_material_file(root, "a.txt", reveal=True)
            real = str(target.resolve())
            self.assertEqual(run.call_args_list[0].args[0], ["/usr/bin/open", real])
            self.assertEqual(run.call_args_list[1].args[0], ["/usr/bin/open", "-R", real])


@unittest.skipIf(os.name != "posix", "Mac 启动脚本专项测试")
class StartScriptPythonTrialTests(unittest.TestCase):
    """系统拦截要说明放行；普通失败和卡死要保留其他 Python 的回退路径。"""

    def _run_trial(self, fake_body, limit=8):
        script = (HELPER.parents[2] / "启动工作台助手.command").read_text(encoding="utf-8")
        block = re.search(r"^# --- 试运行自带 Python 开始 ---\n.*?^# --- 试运行自带 Python 结束 ---$",
                          script, re.S | re.M).group(0)
        with tempfile.TemporaryDirectory() as tmp:
            if fake_body is not None:
                py = Path(tmp) / "runtime" / "python" / "bin" / "python3.12"
                py.parent.mkdir(parents=True)
                py.write_text("#!/bin/sh\n" + fake_body + "\n", encoding="utf-8")
                py.chmod(0o755)
            start = time.monotonic()
            run = subprocess.run(["bash", "-c", "set -e\n" + block], cwd=tmp, input="\n",
                                 capture_output=True, text=True, timeout=30,
                                 env={**os.environ, "WXC_PY_TRIAL_SECONDS": str(limit)})
            return run, time.monotonic() - start

    def assert_blocked_hint(self, run):
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        for text in ("系统设置 → 隐私与安全性", "仍要打开", "重新双击「启动工作台助手」"):
            self.assertIn(text, run.stdout)
        # 「按回车」提示只在真终端窗口里显示，这里核对脚本确实停下来等回车
        script = (HELPER.parents[2] / "启动工作台助手.command").read_text(encoding="utf-8")
        self.assertIn('read -r -p "看完按回车关闭这个窗口..."', script)

    def test_normal_python_passes_silently(self):
        run, _ = self._run_trial("exit 0")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn("隐私与安全性", run.stdout)

    def test_killed_python_without_evidence_does_not_show_hint(self):
        run, _ = self._run_trial("kill -9 $$")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertNotIn("隐私与安全性", run.stdout)

    def test_intercept_evidence_shows_hint(self):
        run, _ = self._run_trial('echo "Operation not permitted" >&2; exit 137')
        self.assert_blocked_hint(run)

    def test_plain_failure_and_stuck_python_fall_back_to_second_python(self):
        for body in (
            "exit 1", "exec sleep 30", "exit 137",
            'printf "PermissionError: [Errno 1] Operation not permitted\\n" >&2; exit 1',
        ):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                launcher = root / "启动工作台助手.command"
                launcher.write_text(
                    (HELPER.parents[2] / "启动工作台助手.command").read_text(encoding="utf-8"), encoding="utf-8",
                )
                bin_dir = root / "runtime" / "python" / "bin"
                bin_dir.mkdir(parents=True)
                first = bin_dir / "python3.12"
                first.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
                first.chmod(0o755)
                log = root / "second-python.log"
                second = bin_dir / "python3"
                second.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_PY_LOG"\nexit 0\n', encoding="utf-8")
                second.chmod(0o755)
                for name in ("updater.py", "server.py"):
                    target = root / "维护用" / "源码" / "helper" / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("# 模拟入口\n", encoding="utf-8")
                started = time.monotonic()
                run = subprocess.run(
                    ["bash", str(launcher)], cwd=root, capture_output=True, text=True, timeout=15,
                    env={**os.environ, "WXC_PY_TRIAL_SECONDS": "1", "FAKE_PY_LOG": str(log)},
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertNotIn("隐私与安全性", run.stdout)
                self.assertLess(time.monotonic() - started, 10)
                calls = log.read_text(encoding="utf-8")
                self.assertIn("updater.py --startup", calls)
                self.assertIn("server.py --open", calls)

    def test_no_bundled_python_skips_trial(self):
        run, _ = self._run_trial(None)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout, "")

    def test_windows_launcher_untouched(self):
        bat = (HELPER.parents[2] / "启动工作台助手.bat").read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("试运行自带 Python", bat)


class StartScriptQuarantineTests(unittest.TestCase):
    def test_mac_start_script_clears_quarantine_on_whole_runtime(self):
        """ffmpeg 在 runtime/bin，只清 runtime/python 时第一次出稿会被系统拦下。"""
        script = (HELPER.parents[2] / "启动工作台助手.command").read_text(encoding="utf-8")
        self.assertRegex(script, r'xattr -dr com\.apple\.quarantine "runtime"')
        self.assertNotIn('xattr -dr com.apple.quarantine "runtime/python"', script)
        if sys.platform != "darwin":
            return
        with tempfile.TemporaryDirectory() as tmp:
            ffmpeg = Path(tmp) / "runtime" / "bin" / "ffmpeg"
            ffmpeg.parent.mkdir(parents=True)
            ffmpeg.write_bytes(b"#!/bin/sh\n")
            subprocess.run(["xattr", "-w", "com.apple.quarantine", "0281;00000000;Chrome;", str(ffmpeg)], check=True)
            block = re.search(r'^if \[ -d "runtime" \]; then\n.*?^fi$', script, re.S | re.M).group(0)
            subprocess.run(["bash", "-c", block], cwd=tmp, check=True)
            left = subprocess.run(["xattr", "-p", "com.apple.quarantine", str(ffmpeg)], capture_output=True)
            self.assertNotEqual(left.returncode, 0)



class C3DeliveryTests(unittest.TestCase):
    request = HttpTests.request
    pair = HttpTests.pair

    def setUp(self):
        HttpTests.setUp(self)
        state_path = Path(self.app.state_dir)
        self.material_root = state_path.parent / f"{state_path.name}-materials"
        self.app.default_material_root = self.material_root
        self.enterContext(mock.patch.object(tasks.urllib.request, "build_opener", side_effect=OSError("离线测试")))

    def make_result(self, wids=("w1", "w2")):
        works = {}
        for index, wid in enumerate(wids, 1):
            works[wid] = {
                "作品ID": wid,
                "发布时间": f"2026-11-2{index}T18:00:00+08:00",
                "发布日期": f"2026-11-2{index}",
                "博主": f"博主{index}",
                "博主username": f"u{index}@finder",
                "封面标题": f"标题{index}",
                "封面标题来源": "平台短标题",
                "视频描述": f"描述{index} #升学",
                "时长秒": 30 + index,
                "数据": {"点赞": index, "评论": index + 1, "转发": 100 - index, "红心": index + 2,
                       "抓取时间": "2026-11-29T12:00:00+08:00"},
                "命中关键词": ["升学"],
                "话题": ["#升学"],
                "作品链接": "",
                "exportId": f"eid_{wid}",
                "objectNonceId": f"nid_{wid}",
                "_coverUrl": f"https://qpic.cn/cover/{wid}?token=cover-secret-{wid}",
            }
        return {
            "模式": "选题雷达", "搜索关键词": ["升学"], "来源": "关键词搜视频（搜索方式 19）",
            "范围": "近一个月", "主排序": "forward", "抓取时间": "2026-11-29T12:00:00+08:00",
            "各关键词统计": [], "提醒": f"共 {len(works)} 条", "作品": works,
        }

    def seed_job(self, owner, wids=("w1", "w2"), job_class=None):
        cls = job_class or workbench.Search
        job = cls(owner, (["升学"], None, None, len(wids), "forward"))
        job.result = self.make_result(wids)
        job.done.set()
        self.app.jobs[job.id] = job
        return job

    def test_cover_url_is_memory_only_and_never_written(self):
        owner = "owner"
        job = self.seed_job(owner, ("w1",))
        public = workbench.public_work(job.result["作品"]["w1"])
        self.assertEqual(public["coverUrl"], "https://qpic.cn/cover/w1?token=cover-secret-w1")
        self.assertNotIn("_coverUrl", public)
        folder = self.app.ensure_job_materialized(owner, job.id)
        rel = storage.to_material_rel(self.material_root, folder)
        sub = folder / radar.radar_folder_name(job.result["作品"]["w1"])
        sub.mkdir(parents=True, exist_ok=True)
        (sub / "video.mp4").write_bytes(b"mp4")
        (sub / tasks.FRAME_FILENAME).write_bytes(b"jpg")
        store = self.app.task_store()
        store.upsert("w1", {
            "封面标题": "标题1", "步骤": "done",
            "结果文件": {"视频": f"{rel}/{sub.name}/video.mp4", "视频画面": f"{rel}/{sub.name}/{tasks.FRAME_FILENAME}"},
            "_coverUrl": "https://qpic.cn/cover/w1?token=cover-secret-w1",
        }, radar_folder=rel)
        excel_bytes = self.app.export(owner, {"id": job.id, "ids": ["w1"], "sort": "forward"})
        with zipfile.ZipFile(io.BytesIO(excel_bytes)) as book:
            excel_text = b"".join(book.read(name) for name in book.namelist() if name.endswith(".xml")).decode("utf-8")
        persisted = [
            folder / radar.RADAR_RESULT_NAME,
            folder / "素材清单.json",
            store.file_path,
        ]
        for path in persisted:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("qpic", text)
            self.assertNotIn("cover-secret", text)
            self.assertNotIn("coverUrl", text)
        self.assertNotIn("qpic", excel_text)
        self.assertNotIn("cover-secret", excel_text)
        listed = self.app.list_tasks(owner)["tasks"][0]
        self.assertIn("/api/media/stream?ticket=", listed["frameUrl"])
        self.assertIn("/api/media/stream?ticket=", listed["videoUrl"])
        self.assertNotIn(str(self.material_root), listed["frameUrl"])

    def test_work_and_pool_metadata_hide_contacts_and_keys_on_disk_and_in_exports(self):
        owner = "owner"
        job = self.seed_job(owner, ("w1",))
        work = job.result["作品"]["w1"]
        work["视频描述"] = "公开选题 微信：demo_contact，详情 https://private.example/test。内容留着。"
        work["封面标题"] = "公开标题 sk-example12345678"
        self.app.pool_store().add("u@finder", "昵称", note="咨询 demo@example.com")
        folder = self.app.ensure_job_materialized(owner, job.id)
        sheet = self.app.export(owner, {"id": job.id, "ids": ["w1"], "sort": "forward"})
        # 表格程序装了 lxml 时会把中文写成 &#数字; 编码，所以按单元格读，原始内容也解码后再查
        cells = xlsx_cell_texts(sheet)
        raw_xml, decoded_xml = xlsx_raw_xml(sheet)
        radar_text = (folder / radar.RADAR_RESULT_NAME).read_text(encoding="utf-8")
        manifest_text = (folder / "素材清单.json").read_text(encoding="utf-8")
        note_text = self.app.pool_store().file_path.read_text(encoding="utf-8")
        for persisted in (cells, raw_xml, decoded_xml, radar_text, manifest_text, note_text):
            for private in ("demo_contact", "private.example", "sk-example12345678", "demo@example.com"):
                self.assertNotIn(private, persisted)
        for persisted in (cells, radar_text, manifest_text):
            self.assertIn("公开选题", persisted)
            self.assertIn("内容留着", persisted)
        self.assertIn("demo_contact", work["视频描述"])

    def test_cover_falls_back_to_thumb_url(self):
        entry = fake_entry("thumb")
        entry["objectDesc"]["media"] = [{"videoPlayLen": 30, "thumbUrl": "https://qpic.cn/thumb?token=thumb-secret"}]
        work = radar._normalize_search_work(entry, "升学", "2026-11-29T12:00:00+08:00", include_cover=True)
        self.assertEqual(workbench.public_work(work)["coverUrl"], "https://qpic.cn/thumb?token=thumb-secret")
        self.assertNotIn("coverUrl", radar.sanitize_radar_value(work))
        self.assertNotIn("_coverUrl", radar.sanitize_radar_value(work))

    def test_frame_is_captured_at_one_third_in_video_folder(self):
        video = self.material_root / "batch" / "work" / "video.mp4"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"mp4")
        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs))
            Path(command[-1]).write_bytes(b"jpg")
            return SimpleNamespace(returncode=0)

        with mock.patch.object(tasks.subprocess, "run", side_effect=fake_run):
            frame = tasks.capture_video_frame(video, 90, ffmpeg=self.material_root / "ffmpeg")
        self.assertEqual(frame, video.parent.resolve() / tasks.FRAME_FILENAME)
        command = calls[0][0]
        self.assertEqual(command[command.index("-ss") + 1], "30.000")
        self.assertEqual(command[command.index("-vf") + 1], "scale=216:-2")
        self.assertEqual(command[command.index("-frames:v") + 1], "1")
        self.assertEqual(frame.parent, video.parent.resolve())

    def test_media_ticket_requires_pairing_and_rejects_boundaries(self):
        video = self.material_root / "batch" / "video.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(b"0123456789")
        self.assertEqual(self.request("/api/media/ticket", data={"path": "batch/video.mp4", "kind": "video"})[0], 401)
        token, _ = self.pair()
        for bad in ("../outside.mp4", str(video), "batch/missing.mp4"):
            with self.subTest(bad=bad):
                self.assertIn(self.request("/api/media/ticket", token=token, data={"path": bad, "kind": "video"})[0], {403, 404})
        if os.name != "nt":
            outside = Path(self.app.state_dir) / "outside.mp4"
            outside.write_bytes(b"outside")
            link = self.material_root / "batch" / "link.mp4"
            link.symlink_to(outside)
            self.assertEqual(self.request("/api/media/ticket", token=token, data={"path": "batch/link.mp4", "kind": "video"})[0], 403)
        self.assertEqual(self.request("/api/media/stream?ticket=bad")[0], 401)

    def test_media_ticket_is_reused_so_progress_refresh_does_not_reload_images(self):
        frame = self.material_root / "batch" / "视频画面.jpg"
        frame.parent.mkdir(parents=True, exist_ok=True)
        frame.write_bytes(b"jpg")
        first = self.app._issue_media_url("owner", self.material_root, "batch/视频画面.jpg", "frame")
        second = self.app._issue_media_url("owner", self.material_root, "batch/视频画面.jpg", "frame")
        self.assertEqual(first, second)
        self.assertNotEqual(first, self.app._issue_media_url("other", self.material_root, "batch/视频画面.jpg", "frame"))
        for value in self.app.media_tickets.values():
            value["expires"] = time.monotonic() + 60
        self.assertNotEqual(first, self.app._issue_media_url("owner", self.material_root, "batch/视频画面.jpg", "frame"))
    def test_cover_image_saved_as_file_without_keeping_the_address(self):
        import tasks as tasks_mod
        folder = self.material_root / "batch" / "w1"
        folder.mkdir(parents=True, exist_ok=True)
        class Reply(io.BytesIO):
            def __init__(self, data, ctype):
                super().__init__(data)
                self.headers = {"Content-Type": ctype}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
        class Opener:
            def __init__(self, data, ctype):
                self.data, self.ctype, self.urls = data, ctype, []
            def open(self, request, timeout=0):
                self.urls.append(request.full_url)
                return Reply(self.data, self.ctype)
        disallowed = Opener(b"image", "image/jpeg")
        self.assertIsNone(tasks_mod.save_cover_image(folder, "http://127.0.0.1/cover", opener=disallowed))
        self.assertEqual(disallowed.urls, [])
        self.assertIsNone(tasks_mod.save_cover_image(folder, "https://qpic.cn/cover", opener=Opener(b"<html>", "text/html")))
        self.assertFalse((folder / "封面.jpg").exists())
        saved = tasks_mod.save_cover_image(folder, "https://qpic.cn/cover?token=secret", opener=Opener(b"\xff\xd8jpg", "image/jpg"))
        self.assertEqual(saved.name, "封面.jpg")
        self.assertEqual(saved.read_bytes(), b"\xff\xd8jpg")
        self.assertEqual([p.name for p in folder.iterdir()], ["封面.jpg"])
        again = Opener(b"new", "image/jpeg")
        self.assertEqual(tasks_mod.save_cover_image(folder, "https://qpic.cn/other", opener=again), saved)
        self.assertEqual(again.urls, [])
        self.assertIsNone(tasks_mod.save_cover_image(folder / "none", "", opener=again))
        self.assertEqual(tasks_mod._task_cover_url({"cover_url": "https://c"}), "https://c")
        self.assertEqual(tasks_mod._task_cover_url(None), "")
    def test_folder_bytes_counts_video_parts_not_pictures(self):
        import tasks as tasks_mod
        folder = self.material_root / "speed"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "a.part").write_bytes(b"x" * 300)
        (folder / "封面.jpg").write_bytes(b"y" * 50)
        self.assertEqual(tasks_mod._folder_bytes(folder), 300)
        self.assertEqual(tasks_mod._folder_bytes(None), 0)
    def test_dismiss_keeps_live_and_completed_records_and_allows_orphaned_queue_entries(self):
        token, _ = self.pair()
        owner = workbench.hashed(token)
        job = self.seed_job(owner, ("w1", "w2", "w3", "w4", "w5"))
        ctx = self.app.prepare_job_context(owner, job.id)
        folder, rel, store = ctx["radar_folder"], ctx["rel_folder"], ctx["task_store"]
        batch = tasks.BatchTaskJob(
            owner, material_root=self.material_root, radar_folder=folder, rel_folder=rel,
            task_store=store, work_items=[{"work_id": "w4", "work_meta": job.result["作品"]["w4"]}],
            mode="video",
        )
        self.app.batch_jobs[batch.id] = batch
        batch._update_item("w4", step="downloading")
        for wid, step in (("w1", "failed"), ("w2", "done"), ("w3", "paused"), ("w5", "queued")):
            store.upsert(wid, {"步骤": step, "模式": "video"}, radar_folder=rel)
        listed = {item["workId"]: item for item in self.app.list_tasks(owner)["tasks"]}
        self.assertEqual(listed["w4"]["step"], "downloading")
        self.assertEqual(listed["w5"]["step"], "interrupted")
        self.assertEqual(store.get("w5", radar_folder=rel)["步骤"], "queued")
        self.assertEqual(self.app.resume_all_tasks(owner, {})["count"], 3)
        keys = [item["任务键"] for item in store.list_tasks()]
        status, _, body = self.request("/api/tasks/dismiss", token=token, data={"taskKeys": keys})
        self.assertEqual(status, 200)
        self.assertEqual(body["removed"], 3)
        self.assertEqual(sorted(item["步骤"] for item in store.list_tasks()), ["done", "downloading"])
        self.assertEqual(self.request("/api/tasks/dismiss", token=token, data={"taskKeys": []})[0], 400)
        batch.done.set()

    def test_download_reuses_verified_video_from_other_batch_without_copying(self):
        owner = "owner"
        old = self.seed_job(owner, ("w1",))
        old_ctx = self.app.prepare_job_context(owner, old.id)
        old_manifest = workbench.manifest.Manifest.load(old_ctx["radar_folder"])
        old_dir = old_ctx["radar_folder"] / old_manifest.works["w1"]["文件夹"]
        old_dir.mkdir(parents=True)
        mp4 = old_dir / "old.mp4"
        mp4.write_bytes(b"verified original")
        frame = old_dir / tasks.FRAME_FILENAME
        frame.write_bytes(b"old frame")
        cover = old_dir / tasks.COVER_FILENAME
        cover.write_bytes(b"old cover")
        source_path = storage.to_material_rel(self.material_root, mp4)
        old_ctx["task_store"].upsert("w1", {"步骤": "done", "结果文件": {"视频": source_path}},
                                    radar_folder=old_ctx["rel_folder"])
        new = self.seed_job(owner, ("w1",))
        new.result["作品"]["w1"].update({"封面标题": "15063864747242953324", "视频描述": "家长先核对报名时间。第二句话"})
        new.result["搜索关键词"] = ["新批次"]
        with mock.patch.object(tasks.media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280"}), \
                mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(service, "start") as start:
            plan = self.app.plan_tasks(owner, {"jobId": new.id, "ids": ["w1"], "mode": "video"})
            self.assertFalse(plan["needsNetwork"])
            started = self.app.start_tasks(owner, {"ticket": plan["ticket"], "agreed": False})
            batch = self.app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))
        start.assert_not_called()
        self.assertNotEqual(started["radarFolder"], old_ctx["rel_folder"])
        self.assertEqual([path.resolve() for path in self.material_root.rglob("*.mp4")], [mp4])
        item = next(item for item in self.app.list_tasks(owner)["tasks"] if item["radarFolder"] == started["radarFolder"])
        self.assertEqual(item["step"], "done")
        self.assertEqual(item["files"]["视频"], source_path)
        self.assertEqual(item["files"]["封面"], storage.to_material_rel(self.material_root, cover))
        self.assertEqual(item["title"], "家长先核对报名时间。")

    def test_media_range_streams_correct_chunks_and_revoke_invalidates_ticket(self):
        payload = bytes(range(256)) * 4
        video = self.material_root / "batch" / "video.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(payload)
        token, _ = self.pair()
        status, _, ticket = self.request("/api/media/ticket", token=token, data={"path": "batch/video.mp4", "kind": "video"})
        self.assertEqual(status, 200)
        url = ticket["url"]
        status, meta, body = self.request(url)
        self.assertEqual(status, 200)
        self.assertIn(b"Accept-Ranges: bytes", meta)
        self.assertEqual(body, payload)
        status, meta, body = self.request(url, headers={"Range": "bytes=100-199"})
        self.assertEqual(status, 206)
        self.assertIn(b"Content-Range: bytes 100-199/1024", meta)
        self.assertEqual(body, payload[100:200])
        status, meta, body = self.request(url, headers={"Range": "bytes=-100"})
        self.assertEqual(status, 206)
        self.assertIn(b"Content-Range: bytes 924-1023/1024", meta)
        self.assertEqual(body, payload[-100:])
        status, meta, _ = self.request(url, headers={"Range": "bytes=2000-"})
        self.assertEqual(status, 416)
        self.assertIn(b"Content-Range: bytes */1024", meta)
        status, meta, body = self.request(url, method="HEAD", headers={"Range": "bytes=0-9"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"")
        self.assertEqual(self.request("/api/revoke", token=token, data={})[0], 200)
        self.assertEqual(self.request(url)[0], 401)

    def run_auto_search(self, *, pool=False, wids=("w1", "w2"), auto_count=2):
        owner = "owner"
        result = self.make_result(wids)
        job_cls = workbench.PoolRefreshJob if pool else workbench.Search

        def fake_search(job):
            job.result = result
            job.done.set()

        def fake_batch(batch):
            batch.done.set()

        with mock.patch.object(job_cls, "run", autospec=True, side_effect=fake_search), \
                mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(workbench.tasks.BatchTaskJob, "run", autospec=True, side_effect=fake_batch):
            if pool:
                self.app.pool_store().add("u1@finder", "博主1")
                offer = self.app.offer_pool_refresh(owner, {
                    "usernames": ["u1@finder"], "names": {"u1@finder": "博主1"}, "days": 30,
                    "sort": "forward", "autoDownload": True, "downloadLimit": auto_count,
                })
                started = self.app.start_pool_refresh(owner, {"ticket": offer["ticket"], "agreed": True})
            else:
                offer = self.app.offer_consent(owner, {
                    "keywords": ["升学"], "days": 30, "limit": len(wids), "sort": "forward",
                    "autoDownload": True, "downloadLimit": auto_count,
                })
                started = self.app.start_search(owner, {"ticket": offer["ticket"], "agreed": True})
            self.assertEqual(offer["autoDownload"]["estimatedBytes"], auto_count * workbench.AUTO_DOWNLOAD_ESTIMATE_BYTES)
            job = self.app.jobs[started["id"]]
            deadline = time.monotonic() + 5
            while job.auto_download_pending and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(job.auto_download_pending)
            self.assertEqual(job.auto_download_error, "")
            self.assertTrue(job.snapshot()["autoDownloadConfirmation"])
            count = min(auto_count, len(wids))
            started_download = self.app.decide_auto_download(owner, {
                "id": job.id, "download": True, "count": count, "ids": list(job.result["作品"]),
            })
            self.assertEqual(started_download["batchId"], job.auto_download_batch_id)
            return job

    def test_keyword_auto_download_queues_all_results_with_standard_video_tasks(self):
        job = self.run_auto_search(wids=("w1", "w2", "w3"), auto_count=3)
        self.assertEqual(len(self.app.batch_jobs), 1)
        batch = self.app.batch_jobs[job.auto_download_batch_id]
        self.assertEqual(batch.ordered_ids, ["w1", "w2", "w3"])
        self.assertEqual(batch.mode, "video")
        self.assertEqual(batch.quality, "standard")
        self.assertEqual(len(self.app.task_store().list_tasks()), 3)
        self.assertTrue(job.auto_download_radar_folder)

    def test_pool_auto_download_uses_cap_without_reducing_result_list(self):
        job = self.run_auto_search(pool=True, wids=("w1", "w2", "w3"), auto_count=2)
        self.assertEqual(len(job.result["作品"]), 3)
        batch = self.app.batch_jobs[job.auto_download_batch_id]
        self.assertEqual(batch.ordered_ids, ["w1", "w2"])
        self.assertEqual(batch.mode, "video")
        self.assertEqual(len(self.app.task_store().list_tasks()), 2)

    def test_auto_download_mandarin_option_reuses_script_queue_for_keyword_and_pool(self):
        for job_class in (workbench.Search, workbench.PoolRefreshJob):
            with self.subTest(source=job_class.__name__):
                job = self.seed_job("owner", ("w1", "w2"), job_class=job_class)
                job.auto_download_limit = 2
                job.auto_download_decision_deadline = time.monotonic() + 180
                choice = {"id": job.id, "download": True, "ids": ["w2", "w1"], "count": 1, "makeScript": True}
                with mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                        mock.patch.object(workbench.tasks, "asr_tools_status") as asr, \
                        mock.patch.object(workbench.tasks.BatchTaskJob, "run", autospec=True, side_effect=lambda batch: batch.done.set()):
                    asr.return_value = {"ready": False, "missing": ["模拟转文字工具"]}
                    waiting = self.app.decide_auto_download("owner", choice)
                    self.assertTrue(waiting["needsAsrRepair"])
                    self.assertFalse(job.auto_download_batch_id)
                    asr.return_value = {"ready": True, "missing": []}
                    confirmed = self.app.decide_auto_download("owner", choice)
                batch = self.app.batch_jobs[confirmed["batchId"]]
                self.assertTrue(batch.done.wait(2))
                job.snapshot()
                self.assertEqual(batch.mode, "script")
                self.assertEqual(batch.ordered_ids, ["w2"])
                self.assertEqual(batch.snapshot()["items"][0]["draftLang"], "mandarin")

    def test_auto_download_rejects_insufficient_disk_at_confirmation_for_keyword_and_pool(self):
        self.app.pool_store().add("u1@finder", "博主1")
        with mock.patch.object(self.app, "material_space", return_value={"materialDir": str(self.material_root), "freeBytes": 50_000_000 - 1}):
            keyword_offer = self.app.offer_consent("owner", {
                "keywords": ["升学"], "days": 30, "limit": 2, "sort": "forward", "autoDownload": True,
            })
            pool_offer = self.app.offer_pool_refresh("owner", {
                "usernames": ["u1@finder"], "days": 30, "sort": "forward", "autoDownload": True,
            })
            self.assertTrue(keyword_offer["ticket"] and pool_offer["ticket"])
            for job_class in (workbench.Search, workbench.PoolRefreshJob):
                with self.subTest(job_class=job_class.__name__):
                    job = self.seed_job("owner", ("w1", "w2"), job_class=job_class)
                    job.auto_download_limit = 2
                    job.auto_download_decision_deadline = time.monotonic() + 180
                    with self.assertRaises(workbench.RequestError) as error:
                        self.app.decide_auto_download("owner", {
                            "id": job.id, "download": True, "count": 2, "ids": ["w1", "w2"],
                        })
                    self.assertEqual(error.exception.status, 409)
                    self.assertIn("少下几条", str(error.exception))
        spec = workbench.auto_download_parameters({"autoDownload": True, "downloadLimit": 2}, 50)
        self.assertEqual(spec["estimatedBytes"], 50_000_000)
        self.assertEqual(self.app.batch_jobs, {})

    def test_done_tasks_hide_files_the_user_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "批次" / "1").mkdir(parents=True)
            (root / "批次" / "1" / "脚本文案.txt").write_text("稿", encoding="utf-8")
            item = {"step": "done", "files": {"视频": "批次/1/视频.mp4", "普通话稿": "批次/1/脚本文案.txt"}}
            kept = workbench.Workbench._drop_missing_files(root, item)
            self.assertEqual(kept["files"], {"普通话稿": "批次/1/脚本文案.txt"})
            self.assertEqual(item["files"]["视频"], "批次/1/视频.mp4")
            gone = {"step": "done", "files": {"视频": "批次/2/视频.mp4", "封面": "批次/2/封面.jpg"}}
            self.assertIsNone(workbench.Workbench._drop_missing_files(root, gone))
            running = {"step": "downloading", "files": {}}
            self.assertIs(workbench.Workbench._drop_missing_files(root, running), running)
    def test_download_timing_uses_default_and_last_twenty_history(self):
        config = workbench.Workbench(self.app.state_dir, download_concurrency=8)
        self.assertEqual(config.download_concurrency, 3)
        self.assertEqual(config.download_timing(6)["seconds"], 22)
        initial = self.app.download_timing(2)
        self.assertEqual(initial["seconds"], 11)
        self.assertEqual(initial["downloadConcurrency"], 3)
        self.assertEqual(self.app.download_timing(6)["seconds"], 22)
        self.assertEqual(initial["historyCount"], 0)
        self.assertIn("10 秒", initial["note"])
        for value in range(1, 26):
            self.app.record_download_duration(value)
        recent = self.app.download_timing(2)
        self.assertEqual(recent["historyCount"], 20)
        self.assertEqual(recent["secondsPerItem"], 15.5)
        self.assertEqual(recent["seconds"], 16)
        self.assertEqual(self.app.download_timing(6)["seconds"], 33)
        saved = self.app.load_state()["download_durations"]
        self.assertEqual(len(saved), 20)
        self.assertEqual(saved[0], 6.0)
        self.assertEqual(saved[-1], 25.0)

    def test_fourth_step_holds_connection_and_all_exit_paths_recover(self):
        owner = "owner"

        class ConnectedApi:
            def channels_connected(self):
                return True

        for reason in ("no", "timeout", "cancel", "closed", "closed"):
            with self.subTest(reason=reason):
                stop_calls = []
                with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                        mock.patch.object(service, "port_open", return_value=False), \
                        mock.patch.object(service, "pid_alive", return_value=True), \
                        mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}) as start, \
                        mock.patch.object(service, "stop_verified", side_effect=lambda: (stop_calls.append("stop"), {"全部正常": True})[1]), \
                        mock.patch.object(workbench.radar, "probe", return_value={"可用": True}), \
                        mock.patch.object(self.app, "api_factory", ConnectedApi):
                    job = workbench.Search(owner, (["升学"], None, None, 2, "forward"), api_factory=ConnectedApi)
                    self.app.jobs[job.id] = job
                    with mock.patch.object(job, "_run_search", return_value=self.make_result(("w1", "w2"))):
                        self.app._run_search_job(job, {"count": 2})
                    self.assertTrue(job.done.is_set())
                    self.assertEqual(job.recovery, "")
                    self.assertEqual(stop_calls, [])
                    self.assertTrue(job.snapshot()["autoDownloadConfirmation"])
                    if reason == "timeout":
                        job.auto_download_decision_deadline = time.monotonic() - 1
                    result = self.app.decide_auto_download(owner, {"id": job.id, "download": False, "reason": reason})
                    self.assertFalse(result["autoDownload"])
                    self.assertEqual(job.auto_download_decision, reason)
                    self.assertEqual(job.recovery, "已结束连接并核对上网设置。")
                    self.assertEqual(stop_calls, ["stop"])
                    start.assert_called_once()

    def test_pending_confirmation_recovers_when_page_is_gone_or_downloader_exits(self):
        for reason in ("closed", "downloader_exited", "sleep"):
            with self.subTest(reason=reason):
                job = self.seed_job("owner", ("w1",))
                job.auto_download_limit = 1
                job.auto_download_decision_deadline = time.monotonic() + 180
                job.network_changed = True
                job.downloader_pid = os.getpid()
                if reason == "closed":
                    job.lease = time.monotonic() - 1
                with mock.patch.object(job, "resumed_from_sleep", return_value=reason == "sleep"), \
                        mock.patch.object(service, "pid_alive", return_value=reason != "downloader_exited"), \
                        mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                        mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop:
                    self.app._watch_auto_download(job)
                self.assertTrue(job.session_cleaned)
                self.assertEqual(job.auto_download_decision, reason)
                stop.assert_called_once()

    def test_preparation_failure_recovers_instead_of_holding_search_connection(self):
        job = self.seed_job("owner", ("w1",))
        job.network_changed = True
        job.downloader_pid = os.getpid()
        with mock.patch.object(job, "run"), \
                mock.patch.object(self.app, "download_timing", side_effect=OSError("mock")), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop:
            self.app._run_search_job(job, {"count": 1})
        self.assertTrue(job.session_cleaned)
        self.assertIn("下载准备失败", job.auto_download_error)
        stop.assert_called_once()

    def test_independent_download_renews_only_when_page_returns(self):
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=self.material_root / "批次",
            rel_folder="批次", task_store=self.app.task_store(), work_items=[], mode="video", quality="standard",
            page_lease_seconds=workbench.LEASE_SECONDS,
        )
        batch._page_lease = time.monotonic() - 1
        batch.renew_page_lease()
        batch._checkpoint_download()
        self.assertGreater(batch._page_lease, time.monotonic())
        batch._page_lease = time.monotonic() - 1
        with self.assertRaisesRegex(workbench.UserError, "等待网页响应超时"):
            batch._checkpoint_download()

    def test_page_timeout_interrupts_current_and_queued_downloads(self):
        result = self.make_result()
        folder = self.material_root / "批次-下载中网页断开"
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=folder, rel_folder=folder.name,
            task_store=self.app.task_store(),
            work_items=[{"work_id": wid, "work_meta": meta, "needs_download": True} for wid, meta in result["作品"].items()],
            mode="video", download_concurrency=1, page_lease_seconds=workbench.DOWNLOAD_LEASE_SECONDS,
            api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
        )

        def expire_page(_api, wid):
            batch._update_item(wid, step="downloading")
            batch._page_lease = time.monotonic() - 1
            batch._checkpoint_download()

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={
                    "pid": os.getpid(), "下载器意外退出时自动恢复网络": True,
                }), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                mock.patch.object(batch, "_download_single", side_effect=expire_page) as download_one:
            batch.run()

        snapshot = batch.snapshot()
        self.assertEqual([item["step"] for item in snapshot["items"]], ["interrupted", "interrupted"])
        self.assertEqual([item["failedStep"] for item in snapshot["items"]], ["downloading", "queued"])
        self.assertIn("等待网页响应超时", snapshot["error"])
        listed = {item["workId"]: item for item in self.app.list_tasks("owner")["tasks"]}
        self.assertEqual([listed[wid]["step"] for wid in ("w1", "w2")], ["interrupted", "interrupted"])
        download_one.assert_called_once()
        stop.assert_called_once()

    def test_download_finishing_keeps_video_and_transcript_after_page_expiry(self):
        result = self.make_result(("w1",))
        folder = (self.material_root / "批次-下载收尾").resolve()
        folder.mkdir(parents=True)
        mp4 = folder / "w1.mp4"
        mp4.write_bytes(b"mp4")
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=folder, rel_folder=folder.name,
            task_store=self.app.task_store(),
            work_items=[{"work_id": "w1", "work_meta": result["作品"]["w1"], "needs_download": True}],
            mode="script", draft_lang="none", pause_seconds=0, download_concurrency=1,
            page_lease_seconds=workbench.LEASE_SECONDS,
            api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
        )

        def complete_one(_api, _wid):
            batch._page_lease = time.monotonic() - 1
            return mp4, "", 1.0

        def fake_transcribe(path, *_args, **_kwargs):
            txt = path.parent / "原始识别稿.txt"
            txt.write_text("识别内容", encoding="utf-8")
            return {"初步判断": "普通话", "判断依据": "模拟"}, {tasks.RAW_TXT: txt}

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={
                    "pid": os.getpid(), "下载器意外退出时自动恢复网络": True,
                }), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                mock.patch.object(batch, "_download_single", side_effect=complete_one), \
                mock.patch.object(batch, "_video_result_files", return_value={
                    "视频": storage.to_material_rel(self.material_root, mp4),
                }), \
                mock.patch.object(tasks.paths, "require_tool", return_value=Path("/fake/ffmpeg")), \
                mock.patch.object(tasks.transcribe, "pick_engine", return_value={"engine": "fake"}), \
                mock.patch.object(tasks.transcribe, "transcribe_one", side_effect=fake_transcribe):
            batch.run()
        snapshot = batch.snapshot()
        self.assertEqual(snapshot["error"], "")
        self.assertEqual(snapshot["items"][0]["step"], "done")
        self.assertIn("视频", snapshot["items"][0]["files"])
        self.assertIn("原始识别稿", snapshot["items"][0]["files"])
        self.assertTrue((folder / "原始识别稿.txt").is_file())
        stop.assert_called_once_with()

    def test_symlinked_radar_and_transcript_paths_are_rejected(self):
        from wxc import manifest

        outside = Path(self.app.state_dir) / "external.txt"
        outside.write_text("保留文件", encoding="utf-8")
        folder = self.material_root / "批次"
        folder.mkdir(parents=True)
        (folder / radar.RADAR_RESULT_NAME).symlink_to(outside)
        with self.assertRaises(workbench.UserError):
            self.app._inspect_works_for_plan(self.material_root, None, "批次", ["w1"], "video")
        (folder / manifest.MANIFEST_NAME).symlink_to(outside)
        with self.assertRaises(workbench.UserError):
            manifest.Manifest.load(folder)
        (folder / manifest.PROCESS_DIR).symlink_to(outside.parent, target_is_directory=True)
        with self.assertRaises(workbench.UserError):
            manifest.output_path(folder / "录像.mp4", manifest.RAW_TXT)
        self.assertEqual(outside.read_text(encoding="utf-8"), "保留文件")

    def test_helper_close_recovers_pending_download_confirmation(self):
        job = self.seed_job("owner", ("w1",))
        job.auto_download_limit = 1
        job.auto_download_decision_deadline = time.monotonic() + 180
        job.network_changed = True
        job.downloader_pid = os.getpid()
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop:
            self.app.close()
        self.assertEqual(job.auto_download_decision, "closed")
        self.assertTrue(job.session_cleaned)
        stop.assert_called_once()

    def test_yes_reuses_the_same_downloader_until_batch_recovery(self):
        owner = "owner"
        stop_calls = []

        class ConnectedApi:
            def channels_connected(self):
                return True

        def complete_one(batch, _api, wid):
            batch._update_item(wid, step="done", progress=100)

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}) as start, \
                mock.patch.object(service, "stop_verified", side_effect=lambda: (stop_calls.append("stop"), {"全部正常": True})[1]), \
                mock.patch.object(workbench.radar, "probe", return_value={"可用": True}), \
                mock.patch.object(self.app, "api_factory", ConnectedApi), \
                mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(workbench.tasks.BatchTaskJob, "_download_single", autospec=True, side_effect=complete_one):
            job = workbench.Search(owner, (["升学"], None, None, 2, "forward"), api_factory=ConnectedApi)
            self.app.jobs[job.id] = job
            with mock.patch.object(job, "_run_search", return_value=self.make_result(("w1", "w2"))):
                self.app._run_search_job(job, {"count": 2})
            started = self.app.decide_auto_download(owner, {
                "id": job.id, "download": True, "count": 2, "ids": ["w1", "w2"],
            })
            batch = self.app.batch_jobs[started["batchId"]]
            self.assertTrue(batch.done.wait(5))
            self.assertTrue(batch.reuse_session)
            self.assertEqual(job.snapshot()["recovery"], "已结束连接并核对上网设置。")
        start.assert_called_once()
        self.assertEqual(stop_calls, ["stop"])

    def test_cancel_auto_download_marks_current_and_remaining_paused(self):
        result = self.make_result(("w1", "w2", "w3"))
        folder = self.material_root / "批次-取消顺便下载"
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=folder,
            rel_folder=folder.name, task_store=self.app.task_store(),
            work_items=[{"work_id": wid, "work_meta": meta, "needs_download": True} for wid, meta in result["作品"].items()],
            mode="video", pause_seconds=0, cancel_to_paused=True,
            api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
        )

        def cancel_one(_api, _wid):
            batch.cancelled.set()
            raise workbench.UserError("任务已取消")

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                mock.patch.object(batch, "_download_single", side_effect=cancel_one):
            batch.run()
        self.assertEqual([item["step"] for item in batch.snapshot()["items"]], ["paused", "paused", "paused"])
        self.assertTrue(all("全部开始" in item["error"] for item in batch.snapshot()["items"]))
        stop.assert_called_once()

    def test_pool_all_time_and_per_account_limit(self):
        parameters = workbench.pool_refresh_parameters({
            "usernames": ["u1@finder"], "days": "all", "perAccountLimit": 2, "sort": "forward",
        })
        self.assertEqual(parameters[1:3], (None, None))
        self.assertEqual(parameters[-1], 2)
        for invalid in ({"days": 90}, {"days": 30, "perAccountLimit": 0}, {"days": 30, "perAccountLimit": 501}):
            with self.subTest(invalid=invalid), self.assertRaises(workbench.RequestError):
                workbench.pool_refresh_parameters({"usernames": ["u1@finder"], "sort": "forward", **invalid})
        api = mock.Mock()
        api.fetch_feeds.return_value = (
            [fake_entry("old", age=2), fake_entry("new", age=0), fake_entry("middle", age=1)],
            {"博主昵称": "博主", "已翻完": True, "翻页数": 3, "扫描作品数": 3},
        )
        result = radar.search_by_accounts_web(
            ["u1@finder"], None, None, api=api, per_account_limit=2, include_cover=False,
        )
        self.assertEqual(list(result["作品"]), ["new", "middle"])
        self.assertEqual(api.fetch_feeds.call_args.kwargs["max_pages"], 500)

    def test_missing_ffmpeg_blocks_ready_and_confirmation_runs_ffmpeg_only_repair(self):
        tools = {"downloader": {"找到": True, "可执行": True}, "ffmpeg": {"找到": False}}
        env = {"下载器": {"匹配": True}, "专用证书已生成": True, "专用证书已信任": True,
               "专用证书私钥存在": True, "关键词搜索脚本": {"状态": "已安装"}, "Excel组件": True,
               "当前已指向采集代理": False, "采集代理端口开启": False, "上网设置备份": "没有"}
        with mock.patch.object(workbench.subprocess, "run", side_effect=[
            SimpleNamespace(stdout=json.dumps(tools)), SimpleNamespace(stdout=json.dumps(env)),
        ]):
            report = workbench.check_environment()
        self.assertFalse(report["ready"])
        self.assertIn("ffmpeg", report["missing"])

        job = self.seed_job("owner", ("w1", "w2"))
        job.auto_download_limit = 2
        job.auto_download_decision_deadline = time.monotonic() + 180
        with mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": False, "missing": ["视频检查工具（FFmpeg）"]}):
            result = self.app.decide_auto_download("owner", {
                "id": job.id, "download": True, "count": 2, "ids": ["w1", "w2"],
            })
        self.assertTrue(result["needsFfmpegRepair"])
        self.assertEqual(self.app.batch_jobs, {})
        self.assertEqual(job.auto_download_decision, "repairing")

        self.material_root.mkdir(parents=True, exist_ok=True)
        fake_ffmpeg = self.material_root / "ffmpeg"
        fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")
        statuses = [
            {"ready": False, "missing": ["FFmpeg", "SenseVoice"], "ffmpeg": None},
            {"ready": False, "missing": ["SenseVoice"], "ffmpeg": fake_ffmpeg},
        ]
        repair = workbench.AsrRepairJob("owner", ffmpeg_only=True)
        with mock.patch.object(workbench.tasks, "asr_tools_status", side_effect=statuses), \
                mock.patch.object(workbench.setup_tools, "install_ffmpeg_from_wheel", return_value={"FFmpeg": "已安装"}) as install_ffmpeg, \
                mock.patch.object(workbench.setup_tools, "install_sensevoice") as install_sensevoice:
            repair.run()
        self.assertTrue(repair.snapshot()["report"]["ready"])
        install_ffmpeg.assert_called_once()
        install_sensevoice.assert_not_called()

    def test_same_download_failure_stops_batch_and_pauses_remaining(self):
        for raw_error, expected_code in (
            ("没找到 FFmpeg。先运行 wxc.py tools setup，再运行 download wait", "ffmpeg_missing"),
            (OSError(28, "No space left on device"), "disk_full"),
        ):
            with self.subTest(expected_code=expected_code):
                result = self.make_result(("w1", "w2", "w3"))
                folder = self.material_root / f"批次-{expected_code}"
                batch = tasks.BatchTaskJob(
                    "owner", material_root=self.material_root, radar_folder=folder,
                    rel_folder=folder.name, task_store=self.app.task_store(),
                    work_items=[{"work_id": wid, "work_meta": meta, "needs_download": True} for wid, meta in result["作品"].items()],
                    mode="video", pause_seconds=0, download_concurrency=1,
                    api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
                )
                with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                        mock.patch.object(service, "port_open", return_value=False), \
                        mock.patch.object(service, "pid_alive", return_value=True), \
                        mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                        mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                        mock.patch.object(batch, "_download_single", side_effect=raw_error if isinstance(raw_error, BaseException) else workbench.UserError(raw_error)) as download_one:
                    batch.run()
                download_one.assert_called_once()
                snap = batch.snapshot()
                self.assertEqual([item["step"] for item in snap["items"]], ["failed", "paused", "paused"])
                self.assertEqual(snap["items"][0]["errorCode"], expected_code)
                self.assertNotIn("wxc.py", snap["items"][0]["error"])
                self.assertNotIn("download wait", snap["items"][0]["error"])
                stop.assert_called_once()

    def test_pause_finishes_current_and_resume_requeues_remaining(self):
        owner = "owner"
        job = self.seed_job(owner, ("w1", "w2", "w3"))
        ctx = self.app.prepare_job_context(owner, job.id)
        batch = tasks.BatchTaskJob(
            owner, material_root=ctx["material_root"], radar_folder=ctx["radar_folder"],
            rel_folder=ctx["rel_folder"], task_store=ctx["task_store"],
            work_items=[{"work_id": wid, "work_meta": meta, "needs_download": True} for wid, meta in job.result["作品"].items()],
            mode="video", pause_seconds=0, download_concurrency=1,
            api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
        )
        self.app.batch_jobs[batch.id] = batch

        def finish_first(_api, wid):
            batch._update_item(wid, step="done", progress=100)
            self.app.pause_all_tasks(owner)

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                mock.patch.object(batch, "_download_single", side_effect=finish_first) as download_one:
            batch.run()
        download_one.assert_called_once()
        self.assertEqual([item["step"] for item in batch.snapshot()["items"]], ["done", "paused", "paused"], batch.snapshot())
        stop.assert_called_once()

        offer = self.app.resume_all_tasks(owner, {})
        self.assertEqual(offer["count"], 2)
        self.assertTrue(offer["needsNetwork"])
        with mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(workbench.tasks.BatchTaskJob, "run", autospec=True, side_effect=lambda current: current.done.set()):
            resumed = self.app.resume_all_tasks(owner, {"ticket": offer["ticket"], "agreed": True})
        resumed_batch = self.app.batch_jobs[resumed["batchId"]]
        self.assertEqual(len(resumed_batch.ordered_ids), 2)
        self.assertEqual(set(resumed_batch.ordered_ids), {"w2", "w3"})
        self.assertNotIn("w1", resumed_batch.ordered_ids)
        self.assertTrue(all(item["mode"] == "video" for item in resumed_batch.items.values()))
        self.assertTrue(resumed_batch.done.is_set())

    def test_bulk_resume_only_starts_the_records_confirmed_for_the_chosen_page(self):
        owner = "owner"
        job = self.seed_job(owner, ("w1", "w2"))
        ctx = self.app.prepare_job_context(owner, job.id)
        store, rel = ctx["task_store"], ctx["rel_folder"]
        store.upsert("w1", {"步骤": "paused", "模式": "video"}, radar_folder=rel)
        store.upsert("w2", {"步骤": "interrupted", "模式": "script"}, radar_folder=rel)
        key_one = store.get("w1", radar_folder=rel)["任务键"]
        key_two = store.get("w2", radar_folder=rel)["任务键"]
        with self.assertRaises(workbench.RequestError) as error:
            self.app.resume_all_tasks(owner, {"taskKeys": []})
        self.assertEqual(error.exception.status, 400)
        offer = self.app.resume_all_tasks(owner, {"taskKeys": [key_one]})
        self.assertTrue(offer["scoped"])
        self.assertEqual(offer["count"], 1)
        with mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(workbench.tasks.BatchTaskJob, "run", autospec=True, side_effect=lambda current: current.done.set()):
            started = self.app.resume_all_tasks(owner, {
                "ticket": offer["ticket"], "agreed": True, "taskKeys": [key_one, key_two],
            })
        self.assertEqual(self.app.batch_jobs[started["batchId"]].ordered_ids, ["w1"])
        self.assertEqual(store.get("w2", radar_folder=rel)["步骤"], "interrupted")

    def test_pause_after_script_download_marks_current_as_resumable(self):
        result = self.make_result(("w1",))
        folder = self.material_root / "批次-出稿暂停"
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=folder,
            rel_folder=folder.name, task_store=self.app.task_store(),
            work_items=[{"work_id": "w1", "work_meta": result["作品"]["w1"], "needs_download": True}],
            mode="script", pause_seconds=0,
            api_factory=lambda: SimpleNamespace(channels_connected=lambda: True),
        )

        def finish_download(_api, wid):
            batch._update_item(wid, step="transcribing", progress=100)
            batch.pause_requested.set()

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop, \
                mock.patch.object(batch, "_download_single", side_effect=finish_download), \
                mock.patch.object(batch, "_run_transcribe_phase") as transcribe:
            batch.run()
        item = batch.snapshot()["items"][0]
        self.assertEqual(item["step"], "paused")
        self.assertEqual(item["failedStep"], "transcribing")
        self.assertIn("视频已下完", item["error"])
        transcribe.assert_not_called()
        stop.assert_called_once()

    def test_resume_existing_valid_video_only_rechecks_without_downloader(self):
        owner = "owner"
        job = self.seed_job(owner, ("w1",))
        ctx = self.app.prepare_job_context(owner, job.id)
        manifest_obj = workbench.manifest.Manifest.load(ctx["radar_folder"])
        sub = ctx["radar_folder"] / manifest_obj.works["w1"]["文件夹"]
        sub.mkdir(parents=True, exist_ok=True)
        mp4 = sub / "video.mp4"
        mp4.write_bytes(b"already-downloaded")
        self.app.task_store().upsert("w1", {
            "步骤": "failed", "失败步骤": "downloading", "失败原因": "缺少视频检查工具",
            "模式": "video", "画质": "standard",
        }, radar_folder=ctx["rel_folder"])
        offer = self.app.resume_all_tasks(owner, {})
        frame = sub / tasks.FRAME_FILENAME
        with mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(tasks, "inspect_existing_video", return_value={"ready": True, "mp4": mp4, "reason": "", "width_height": "720x1280"}), \
                mock.patch.object(tasks, "capture_video_frame", side_effect=lambda *_a, **_kw: (frame.write_bytes(b"jpg"), frame)[1]), \
                mock.patch.object(service, "start") as start:
            resumed = self.app.resume_all_tasks(owner, {"ticket": offer["ticket"], "agreed": True})
            batch = self.app.batch_jobs[resumed["batchId"]]
            self.assertTrue(batch.done.wait(5))
        start.assert_not_called()
        self.assertEqual(batch.snapshot()["items"][0]["step"], "done")
        self.assertFalse(batch.items["w1"]["needs_download"])

    def rolling_batch(self):
        wids = [f"w{i}" for i in range(1, 7)]
        job = self.seed_job("owner", wids)
        ctx = self.app.prepare_job_context("owner", job.id)

        class FakeDownloader:
            def __init__(self):
                self.lock = threading.Lock()
                self.created = {}
                self.started = {}
                self.finished = {}
                self.lookups = []
                self.slots = 0
                self.peak = 0
                self.start_events = [threading.Event() for _ in wids]

            def channels_connected(self):
                return True

            def require_channels(self):
                pass

            def fetch_feed_profile(self, oid="", **_options):
                with self.lock:
                    self.lookups.append(time.monotonic())
                return fake_entry(oid, age=0)

            def create_tasks(self, objects):
                obj, = objects
                wid = str(obj["content"]["id"])
                task_id = int(wid[1:])
                with self.lock:
                    self.created[task_id] = Path(obj["download_dir"]) / f"{wid}.mp4"
                return [{"code": 0, "data": {"id": task_id}}]

            def start_tasks(self, ids):
                task_id, = ids
                with self.lock:
                    self.started[task_id] = self.created[task_id]
                    self.slots += 1
                    self.peak = max(self.peak, self.slots)
                    self.start_events[len(self.started) - 1].set()
                return [{"task_id": task_id, "success": True}]

            def complete(self, task_id, error=""):
                path = self.started[task_id]
                if not error:
                    path.write_bytes(b"mp4")
                with self.lock:
                    self.finished[task_id] = (
                        {"id": task_id, "status": 6, "error": error} if error else
                        {"id": task_id, "status": 5, "files": [{"kind": "video", "file_path": str(path)}]}
                    )
                    self.slots -= 1

            def list_tasks(self):
                with self.lock:
                    return [self.finished[i] if i in self.finished else {"id": i, "status": 2, "progress": 25}
                            for i in self.started]

        fake = FakeDownloader()
        batch = tasks.BatchTaskJob(
            "owner", material_root=self.material_root, radar_folder=ctx["radar_folder"],
            rel_folder=ctx["rel_folder"], task_store=ctx["task_store"],
            work_items=[{"work_id": wid, "work_meta": job.result["作品"][wid]} for wid in wids],
            mode="video", pause_seconds=0.04, poll_interval=0.01, api_factory=lambda: fake,
        )
        self.app.batch_jobs[batch.id] = batch
        self.enterContext(mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()))
        self.enterContext(mock.patch.object(service, "port_open", return_value=False))
        self.enterContext(mock.patch.object(service, "pid_alive", return_value=True))
        self.enterContext(mock.patch.object(service, "start", return_value={"pid": os.getpid(), "下载器意外退出时自动恢复网络": True}))
        stop = self.enterContext(mock.patch.object(service, "stop_verified", return_value={"全部正常": True}))
        self.enterContext(mock.patch.object(tasks, "capture_video_frame", side_effect=workbench.UserError("模拟没有画面")))
        thread = threading.Thread(target=batch.run, daemon=True)
        self.addCleanup(thread.join, 5)
        self.addCleanup(batch.cancelled.set)
        return fake, batch, thread, stop

    def test_rolling_two_downloads_keep_refilling_during_checks_and_isolate_one_failure(self):
        fake, batch, thread, stop = self.rolling_batch()
        checking = threading.Event()
        release = threading.Event()
        first_checked = []

        def verify(path, _duration):
            if not first_checked:
                first_checked.append(path.stem)
                checking.set()
                if not release.wait(5):
                    raise AssertionError("没有放行文件检查")
            return {"已检查": True, "通过": True, "宽高": "720x1280"}

        with mock.patch.object(tasks.media, "verify_download", side_effect=verify):
            thread.start()
            try:
                self.assertTrue(fake.start_events[1].wait(5), batch.snapshot())
                self.assertEqual(len(fake.created), 2)
                first, second = list(fake.started)
                fake.complete(second)
                self.assertTrue(checking.wait(5), batch.snapshot())
                self.assertTrue(fake.start_events[2].wait(5), batch.snapshot())
                fake.complete(first, "单条模拟失败")
                self.assertTrue(fake.start_events[3].wait(5), batch.snapshot())
                fake.complete(list(fake.started)[2])
                self.assertTrue(fake.start_events[4].wait(5), batch.snapshot())
                fake.complete(list(fake.started)[3])
                self.assertTrue(fake.start_events[5].wait(5), batch.snapshot())
                for task_id in list(fake.started)[4:]:
                    fake.complete(task_id)
                release.set()
                self.assertTrue(batch.done.wait(5), batch.snapshot())
            finally:
                release.set()
                if not batch.done.is_set():
                    batch.cancelled.set()
                    thread.join(5)
        self.assertEqual(fake.peak, 2)
        self.assertEqual(len(fake.started), 6)
        self.assertTrue(all(later - earlier >= 0.035 for earlier, later in zip(fake.lookups, fake.lookups[1:])))
        items = batch.snapshot()["items"]
        self.assertEqual([item["workId"] for item in items], [f"w{i}" for i in range(1, 7)])
        self.assertEqual([item["workId"] for item in items if item["step"] == "failed"], [f"w{first}"])
        self.assertEqual(sum(item["step"] == "done" for item in items), 5)
        stop.assert_called_once()

    def test_rolling_pause_finishes_two_active_downloads_and_individual_cancel_keeps_other_items(self):
        fake, batch, thread, stop = self.rolling_batch()
        with mock.patch.object(tasks.media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280"}):
            thread.start()
            self.assertTrue(fake.start_events[1].wait(5), batch.snapshot())
            queued = next(item for item in batch.snapshot()["items"] if item["step"] == "queued")
            self.assertEqual(self.app.cancel_tasks("owner", {"taskKey": queued["taskKey"]}), {"cancelled": 1})
            self.assertEqual(self.app.pause_all_tasks("owner"), {"paused": 1})
            for task_id in list(fake.started):
                fake.complete(task_id)
            self.assertTrue(batch.done.wait(5), batch.snapshot())
        self.assertEqual(len(fake.started), 2)
        steps = [item["step"] for item in batch.snapshot()["items"]]
        self.assertEqual(sorted(steps), ["done", "done", "interrupted", "paused", "paused", "paused"])
        stop.assert_called_once()

    def test_rolling_disk_full_stops_other_active_download_and_empty_slots(self):
        fake, batch, thread, stop = self.rolling_batch()
        thread.start()
        self.assertTrue(fake.start_events[1].wait(5), batch.snapshot())
        fake.complete(next(iter(fake.started)), "No space left on device")
        self.assertTrue(batch.done.wait(5), batch.snapshot())
        self.assertEqual(len(fake.started), 2)
        steps = [item["step"] for item in batch.snapshot()["items"]]
        self.assertEqual(sorted(steps), ["failed", "paused", "paused", "paused", "paused", "paused"])
        stop.assert_called_once()

    def test_batch_plan_has_no_twenty_or_hundred_item_hard_cap(self):
        owner = "owner"
        wids = tuple(f"w{index}" for index in range(101))
        job = self.seed_job(owner, wids)
        with mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": True, "missing": []}):
            for mode in ("video", "script"):
                with self.subTest(mode=mode):
                    plan = self.app.plan_tasks(owner, {"jobId": job.id, "ids": list(wids), "mode": mode})
                    self.assertEqual(len(plan["items"]), 101)
                    self.assertEqual(plan["needDownloadCount"], 101)



class C3BrowserTests(unittest.TestCase):
    def run_js(self, harness):
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 node 执行网页测试")
        page = HELPER.parents[2] / "工作台原型" / "视频号选题工作台-原型.html"
        result = subprocess.run([node, "-e", harness, str(page)], text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_real_page_has_four_tabs_and_no_demo_content(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
assert.doesNotMatch(html, /示例|演示|demo/i);
assert.doesNotMatch(html, /MOCK_|DEMO_|batchVideos|demo-only|一次最多出稿 20|一次最多选择 20/);
for (const tab of ["keywords", "bloggers", "downloads", "library"]) {
  assert.match(html, new RegExp(`data-tab="${tab}"`));
}
// 「未完成」不在顶栏，在下载队列页标题旁边切换
assert.doesNotMatch(html, /data-tab="previous"/);
assert.match(html, /data-switch-tab="previous">未完成/);
assert.match(html, /data-switch-tab="downloads">下载队列/);
assert.match(html, /id="nav-library-count"/);
assert.match(html, /id="view-downloads"/);
assert.match(html, /id="view-library"/);
assert.match(html, /id="kw-limit" type="number" value="50"/);
assert.match(html, /id="auto-confirm-count" type="number"/);
assert.match(html, /if \(state\.tab === "library"\) renderLiveDownloadsTab\(\)/);
assert.doesNotMatch(html, /id="pool-auto-limit"|id="kw-auto-details"|id="pool-auto-details"/);
assert.match(html, /请先双击「启动工作台助手」，再从它打开的网页使用/);
const ids = new Set([...html.matchAll(/\bid="([A-Za-z0-9_-]+)"/g)].map(m => m[1]));
const refs = new Set([...html.matchAll(/\$\("([A-Za-z0-9_-]+)"\)/g)].map(m => m[1]));
assert.deepEqual([...refs].filter(id => !ids.has(id)), []);
const modeCode = html.slice(html.indexOf("  const config = window.WXC_WORKBENCH"), html.indexOf("  const liveResult ="));
const body = {innerHTML: ""};
new Function("window", "location", "document", modeCode)({}, {origin: "file://", search: ""}, {body});
assert.equal(body.innerHTML.includes("请先双击「启动工作台助手」"), true);
assert.equal(body.innerHTML.includes("关键词搜视频"), false);
""")

    def test_search_progress_retries_and_visibility_wakes_polling(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");

async function test() {
  const retryStart = html.indexOf("  const LIVE_PROGRESS_RETRY_MS");
  const retryCode = html.slice(retryStart, html.indexOf("  function showLiveEnvironment", retryStart));
  let now = 0;
  let calls = 0;
  const fakeDate = {now: () => now};
  const advance = async ms => { now += ms; };
  const retry = new Function(
    "helperRequest", "delay", "Date", retryCode + "return helperRequestWithRetry;"
  )(async () => {
    calls += 1;
    if (calls === 1) {
      now += 3500;
      throw new Error("模拟一次超时");
    }
    return {done: true, rows: [{id: "w1"}]};
  }, advance, fakeDate);
  const result = await retry("search/progress", {data: {id: "job-1"}});
  assert.equal(calls, 2);
  assert.deepEqual(result.rows.map(row => row.id), ["w1"]);

  for (const status of [500, 502, 503, 504]) {
    let temporaryCalls = 0;
    const temporaryError = new Function(
      "helperRequest", "delay", "Date", retryCode + "return helperRequestWithRetry;"
    )(async () => {
      temporaryCalls += 1;
      if (temporaryCalls === 1) {
        const error = new Error(`临时错误 ${status}`);
        error.status = status;
        throw error;
      }
      return {done: true, rows: [{id: `after-${status}`}]};
    }, advance, fakeDate);
    const recovered = await temporaryError("search/progress");
    assert.equal(temporaryCalls, 2);
    assert.equal(recovered.rows[0].id, `after-${status}`);
  }

  for (const status of [401, 404]) {
    let invalidCalls = 0;
    const invalidTask = new Function(
      "helperRequest", "delay", "Date", retryCode + "return helperRequestWithRetry;"
    )(async () => {
      invalidCalls += 1;
      const error = new Error(`明确失效 ${status}`);
      error.status = status;
      throw error;
    }, advance, fakeDate);
    await assert.rejects(invalidTask("search/progress"), new RegExp(`明确失效 ${status}`));
    assert.equal(invalidCalls, 1);
  }

  now = 0;
  let downCalls = 0;
  const alwaysDown = new Function(
    "helperRequest", "delay", "Date", retryCode + "return helperRequestWithRetry;"
  )(async () => {
    downCalls += 1;
    now += 3500;
    throw new Error("模拟持续断开");
  }, advance, fakeDate);
  await assert.rejects(alwaysDown("search/progress"), /模拟持续断开/);
  assert.ok(now >= 120000 && now < 130000, `实际重试时长 ${now}`);
  assert.ok(downCalls > 1);

  const pollStart = html.indexOf("  function setupLiveSearchPolling(");
  const pollCode = html.slice(pollStart, html.indexOf("  async function runLiveSearch(", pollStart));
  const listeners = {};
  const fakeDocument = {
    visibilityState: "hidden",
    addEventListener(name, handler) { listeners[name] = handler; },
  };
  const search = {};
  let timerCount = 0;
  let pending = null;
  const fakeSetTimeout = (fn, ms) => {
    timerCount += 1;
    pending = {fn, ms, cleared: false};
    return pending;
  };
  const fakeClearTimeout = timer => { timer.cleared = true; };
  let tasksRefreshed = 0;
  const taskTimer = {cleared: false};
  const polling = new Function(
    "document", "liveSearch", "setTimeout", "clearTimeout", "liveTasksRunning", "liveTaskPollTimer", "refreshLiveTasks",
    pollCode + "return {setupLiveSearchPolling, pollLiveSearchWhenVisible};"
  )(fakeDocument, search, fakeSetTimeout, fakeClearTimeout, true, taskTimer, () => { tasksRefreshed += 1; });
  polling.setupLiveSearchPolling(search);
  assert.equal(typeof listeners.visibilitychange, "function");
  listeners.visibilitychange();
  fakeDocument.visibilityState = "visible";
  listeners.visibilitychange();
  await search.waitForNextPoll();
  assert.equal(timerCount, 0, "切回前台后不应再等 900ms");
  assert.equal(tasksRefreshed, 1);
  assert.ok(taskTimer.cleared);

  const waiting = search.waitForNextPoll();
  assert.equal(timerCount, 1);
  listeners.visibilitychange();
  await waiting;
  assert.equal(pending.cleared, true, "等待中的轮询应立即被唤醒");

  let retryCalls = 0;
  let activeRequests = 0;
  let maxActiveRequests = 0;
  const retryWithWake = new Function(
    "helperRequest", "delay", "Date", retryCode + "return helperRequestWithRetry;"
  )(async () => {
    retryCalls += 1;
    activeRequests += 1;
    maxActiveRequests = Math.max(maxActiveRequests, activeRequests);
    activeRequests -= 1;
    if (retryCalls === 1) {
      const error = new Error("重试前暂时不可用");
      error.status = 503;
      throw error;
    }
    return {done: true, rows: [{id: "wake-retry"}]};
  }, advance, fakeDate);
  const beforeRetryTimer = timerCount;
  const retryResultPromise = retryWithWake("search/progress", {}, search.waitForNextPoll);
  for (let index = 0; index < 10; index += 1) await Promise.resolve();
  assert.equal(timerCount, beforeRetryTimer + 1, "重试也应使用可唤醒等待");
  listeners.visibilitychange();
  listeners.visibilitychange();
  const retryResult = await retryResultPromise;
  assert.equal(retryResult.rows[0].id, "wake-retry");
  assert.equal(retryCalls, 2);
  assert.equal(maxActiveRequests, 1, "前台事件不能造成并发进度请求");
  assert.match(html, /helperRequestWithRetry\("search\/progress"/);
  assert.match(html, /helperRequestWithRetry\(progressPath/);
}
test().catch(error => { console.error(error); process.exitCode = 1; });
""")

    def test_recovery_progress_keeps_actual_search_open_until_final(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  async function runLiveSearch(");
const runCode = html.slice(start, html.indexOf("  function cancelLiveSearch(", start));

async function runCase(recovery, autoDownloadError) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, {
      hidden: false, disabled: false, checked: false, textContent: "", innerHTML: "",
      classList: {add() {}, remove() {}, toggle() {}}, focus() {},
    });
    return elements.get(id);
  };
  const phases = [];
  const responses = [
    {done: false, phase: "restoring", stage: "恢复并核对上网设置"},
    {
      done: true, phase: "done", error: "", note: "已保留 1 条", recovery, autoDownloadError,
      rows: [{id: "w1"}], captured: "2026-12-02T12:00:00", keywords: ["升学"], radarFolder: "批次",
      autoDownload: false, autoDownloadConfirmation: false, autoDownloadPending: false,
      partial: false, partialReasons: [], nextSteps: [], networkChanged: true,
    },
  ];
  let liveSearch = null;
  let polls = 0;
  let closes = 0;
  let renders = 0;
  let failures = 0;
  let errorModals = 0;
  const liveResult = {};
  const state = {kwWordFilter: new Set(["旧"]), selectedIds: new Set(["w0"])};
  const run = new Function(
    "liveSearch", "$", "helperRequest", "helperRequestWithRetry", "setupLiveSearchPolling",
    "updateSearchProgressModal", "cancelLiveSearch", "runClearWechatCacheAction", "delay",
    "liveResult", "state", "renderKeywordsTab", "showSearchErrorModal", "joinNotice",
    "showAutoDownloadConfirmation", "refreshLiveTasks", "pendingAutoDecision", "forceCloseConsent",
    "updateAutoDownloadUI", "showLiveFailure",
    runCode + "return runLiveSearch;"
  )(
    liveSearch, $,
    async () => ({id: "job-1", needsWechatRestart: false}),
    async () => {
      polls += 1;
      assert.ok(responses.length, "恢复完成后不应继续轮询");
      return responses.shift();
    },
    search => { search.waitForNextPoll = async () => {}; search.pollNow = () => {}; },
    progress => { phases.push(progress.phase); },
    () => {}, () => {}, async () => {},
    liveResult, state,
    () => { renders += 1; },
    () => { errorModals += 1; },
    (...parts) => parts.map(part => String(part || "").trim()).filter(Boolean).join(" "),
    () => { throw new Error("不应进入下载确认"); },
    async () => { throw new Error("不应启动下载刷新"); },
    null,
    () => { closes += 1; },
    () => {},
    () => { failures += 1; }
  );
  await run("ticket");
  return {liveResult, phases, polls, closes, renders, failures, errorModals};
}

async function test() {
  const success = await runCase("已结束连接并核对上网设置。", "");
  assert.equal(success.polls, 2);
  assert.deepEqual(success.phases, ["starting", "restoring"]);
  assert.equal(success.renders, 1);
  assert.equal(success.closes, 1);
  assert.equal(success.failures, 0);
  assert.equal(success.liveResult.rows[0].id, "w1");
  assert.match(success.liveResult.note, /已结束连接/);
  assert.equal(success.liveResult.isError, false);

  const failed = await runCase("上网设置未能核对一致。", "上网设置未能核对一致。");
  assert.equal(failed.polls, 2);
  assert.deepEqual(failed.phases, ["starting", "restoring"]);
  assert.equal(failed.closes, 1);
  assert.equal(failed.errorModals, 0);
  assert.equal(failed.liveResult.rows[0].id, "w1");
  assert.match(failed.liveResult.note, /未能核对一致/);
  assert.equal(failed.liveResult.isError, true);
}
test().catch(error => { console.error(error); process.exitCode = 1; });
""")

    def test_auto_download_estimate_space_and_hundred_warning(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const code = html.slice(html.indexOf("  function parallelDownloadSeconds("), html.indexOf("  async function refreshMaterialSpace("));
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {
    id, hidden: false, disabled: false, checked: false, value: "", valueAsNumber: 0, textContent: "",
    classList: {add() {}, remove() {}, toggle() {}},
  });
  return elements.get(id);
};
$("kw-limit").value = "50";
const pendingAutoDecision = {found: 50, count: 50, secondsPerItem: 10, historyCount: 0};
const mod = new Function(
  "$", "liveMaterialDir", "liveMaterialFreeBytes", "liveFfmpegReady", "liveSearch", "pendingAutoDecision",
  "AUTO_DOWNLOAD_BYTES", "LONG_BATCH_WARNING", "currentPoolSelection",
  code + "return {updateAutoDownloadUI, updateAutoDownloadDecisionUI, formatAutoSize, formatAutoDuration, formatDecisionCountdown, setFree: v => { liveMaterialFreeBytes = v; }};"
)($, "/tmp/materials", 2_000_000_000, null, null, pendingAutoDecision, 25_000_000, "超过 100 条", () => new Set([1]));
$("auto-confirm-count").valueAsNumber = 50;
mod.updateAutoDownloadDecisionUI();
assert.match($("auto-confirm-size").textContent, /约 1.25 GB/);
assert.match($("auto-confirm-time").textContent, /约 4 分钟.*每条约 10 秒/);
assert.equal($("auto-confirm-yes").disabled, false);
assert.equal(mod.formatAutoSize(25_000_000), "约 25 MB");
assert.equal(mod.formatAutoSize(750_000_000), "约 750 MB");
assert.equal(mod.formatAutoDuration(30), "不到 1 分钟");
assert.equal(mod.formatAutoDuration(4800), "约 1 小时 20 分");
assert.equal(mod.formatDecisionCountdown(161), "2 分 41 秒后没选就只看数据");
mod.setFree(1_000_000_000);
mod.updateAutoDownloadDecisionUI();
assert.equal($("auto-confirm-space-error").hidden, false);
assert.equal($("auto-confirm-yes").disabled, true);
mod.setFree(4_000_000_000);
pendingAutoDecision.found = 101;
$("auto-confirm-count").valueAsNumber = 101;
mod.updateAutoDownloadDecisionUI();
assert.equal($("auto-confirm-count-warning").hidden, false);
assert.match($("auto-confirm-size").textContent, /约 2.53 GB/);
$("kw-limit").value = "101";
mod.updateAutoDownloadUI();
assert.equal($("kw-count-warning").hidden, false);
assert.match(html, /搜完会先问你要不要下载，下完再恢复上网设置/);
$("auto-confirm-count").valueAsNumber = 999;
mod.updateAutoDownloadDecisionUI();
assert.equal(pendingAutoDecision.count, 101);
assert.equal($("auto-confirm-count").value, "101");
$("auto-confirm-count").value = "0";
$("auto-confirm-count").valueAsNumber = 0;
mod.updateAutoDownloadDecisionUI();
assert.equal(pendingAutoDecision.count, 1);
""")

    def test_short_filter_and_batch_estimates(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const splitCode = html.slice(html.indexOf("  function splitShortRows("), html.indexOf("  function getKeywordFiltered("));
assert.doesNotMatch(html, /勾选前|topn-ctl|selectTopN/);
const shortStart = html.indexOf("  function applyShortFilter(");
const shortCode = html.slice(shortStart, html.indexOf('  document.querySelectorAll("[data-short-toggle]")', shortStart));
const kwRows = [{id:"k-short",duration:10},{id:"k-unknown",duration:null},{id:"k-long",duration:40}];
const poolRows = [{id:"p-short",duration:20},{id:"p-unknown",duration:0},{id:"p-long",duration:50}];
const tabSelectedIds = {keywords:new Set(["old","k-short","k-unknown","k-long"]), bloggers:new Set(["old-p","p-short","p-unknown","p-long"])};
const state = {selectedIds:tabSelectedIds.keywords, kwTopN:20, poolTopN:20, hideShort:true, shortSec:30, poolSort:"forward"};
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {value:"20"});
  return elements.get(id);
};
const mod = new Function(
  "state", "$", "getKeywordFiltered", "currentRows", "renderKeywordsTab", "renderBloggersTab", "showToast",
  "tabSelectedIds", "getKeywordResults", "livePoolResult", "sortWebRows", "renderCurrentTab", "resetPage",
  splitCode + shortCode + "return {splitShortRows, applyShortFilter};"
)(
  state, $, () => kwRows, () => poolRows, () => {}, () => {}, () => {}, tabSelectedIds,
  () => ({rows:kwRows}), {rows:poolRows}, rows => rows.slice(), () => {}, () => {},
);
tabSelectedIds.keywords = new Set(["k-short", "k-unknown", "k-long"]);
tabSelectedIds.bloggers = new Set(["p-short", "p-unknown", "p-long"]);
mod.applyShortFilter();
assert.deepEqual([...tabSelectedIds.keywords], ["k-unknown", "k-long"]);
assert.deepEqual([...tabSelectedIds.bloggers], ["p-unknown", "p-long"]);
assert.deepEqual(mod.splitShortRows(kwRows).rows.map(v => v.id), ["k-unknown", "k-long"]);

const modalCode = html.slice(html.indexOf("  function parallelDownloadSeconds("), html.indexOf("  function formatAutoSize(")) +
  html.slice(html.indexOf("  function openDownloadModal("), html.indexOf("  function resolveModalExportRows("));
const dlEls = new Map();
const dlEl = id => {
  if (!dlEls.has(id)) dlEls.set(id, {hidden:true, textContent:"", innerHTML:"", checked:false, dataset:{}, classList:{add(){},remove(){},toggle(){}}});
  return dlEls.get(id);
};
const modalState = {dlQuality:"标准 720p", pendingDlIds:[], pendingDlMode:"script", pendingBatch:false, pendingExportRows:null, dlExportScope:"all"};
const runModal = new Function("state", "liveMaterialDir", "liveHasAiKey", "$", "showToast", "getVideo", "escapeXml", "document", "liveDownloadTiming",
  modalCode + "return openDownloadModal;"
)(modalState, "/tmp/materials", false, dlEl, () => { throw new Error("旧 20 条限制仍在"); }, () => ({title:"标题",blogger:"博主"}), String,
  {querySelector: () => null, querySelectorAll: () => []}, {});
const ids101 = Array.from({length:101}, (_, i) => `w${i}`);
runModal(ids101, "script", true);
assert.equal(dlEl("dl-count-warning").hidden, false);
assert.match(dlEl("dl-modal-note").textContent, /约 211 分钟/);
runModal(ids101, "video", true);
assert.equal(dlEl("dl-count-warning").hidden, false);
assert.match(dlEl("dl-modal-note").textContent, /约 9 分钟/);
runModal(ids101.slice(0, 21), "video", true);
assert.equal(dlEl("dl-count-warning").hidden, true);
""")

    def test_exports_respect_picker_cancel_fallback_and_write_failure(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  async function chooseSaveTarget(");
const end = html.indexOf("  function renderLiveTasksPanel(", start);
const load = new Function("window", "document", "URL", "setTimeout",
  html.slice(start, end) + "return {chooseSaveTarget, saveExportBlob};");
const args = ["选题表.xlsx", "Excel 表格", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"];
async function main() {
  const unsupported = load({}, {}, {}, () => {});
  assert.deepEqual(await unsupported.chooseSaveTarget(...args), {handle: null});
  const cancelled = load({showSaveFilePicker: async () => { throw {name: "AbortError"}; }}, {}, {}, () => {});
  assert.equal(await cancelled.chooseSaveTarget(...args), null);
  const events = [];
  const link = {click: () => events.push("click")};
  const fallback = load({}, {createElement: () => link}, {
    createObjectURL: () => "blob:test",
    revokeObjectURL: url => events.push("revoke:" + url),
  }, work => work());
  await fallback.saveExportBlob(await fallback.chooseSaveTarget(...args), {}, args[0]);
  assert.equal(link.download, args[0]);
  assert.deepEqual(events, ["click", "revoke:blob:test"]);

  const handle = {createWritable: async () => ({
    write: async () => { events.push("write"); throw new Error("disk full"); },
    close: async () => events.push("close"),
    abort: async () => events.push("abort"),
  })};
  const available = load({showSaveFilePicker: async opts => {
    assert.equal(opts.suggestedName, args[0]);
    assert.deepEqual(opts.types[0].accept[args[2]], [args[3]]);
    return handle;
  }}, {}, {}, () => {});
  const target = await available.chooseSaveTarget(...args);
  assert.equal(target.handle, handle);
  await assert.rejects(available.saveExportBlob(target, {}, args[0]), /disk full/);
  assert.deepEqual(events.slice(2), ["write", "abort"]);
}
main().catch(error => { console.error(error); process.exitCode = 1; });
""")

    def test_preview_finds_script_for_search_rows_from_any_task_record(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const code = html.slice(html.indexOf("  function getLiveTaskByKey("), html.indexOf("  function splitVideoText(")) +
  html.slice(html.indexOf("  function getLiveTask("), html.indexOf("  function renderLiveRowActions(")) +
  html.slice(html.indexOf("  function getDoneScriptTabs("), html.indexOf("  function renderLiveDoneReader(")) +
  html.slice(html.indexOf("  function previewTasksFor("), html.indexOf("  function renderPreviewDraft("));
const state = {tab: "keywords"};
const liveResult = {radarFolder: "新批"};
const livePoolResult = {radarFolder: ""};
const liveTaskMap = new Map();
let liveTaskList = [];
const load = () => new Function("state", "liveResult", "livePoolResult", "liveTaskMap", "liveTaskList",
  code + "return previewTasksFor;")(state, liveResult, livePoolResult, liveTaskMap, liveTaskList);
const videoOnly = {taskKey: "新批::w1", workId: "w1", radarFolder: "新批", mode: "video", step: "done", files: {"视频": "新批/w1.mp4"}};
const oldScript = {taskKey: "旧批::w1", workId: "w1", radarFolder: "旧批", mode: "script", step: "done",
  files: {"普通话稿": "旧批/脚本文案.txt"}};
videoOnly.files["粤语逐字稿"] = "新批/粤语逐字稿.txt";
liveTaskMap.set(videoOnly.taskKey, videoOnly);
liveTaskMap.set(oldScript.taskKey, oldScript);
liveTaskList.push(videoOnly, oldScript);
let found = load()("w1", "");
assert.equal(found.own, videoOnly);
assert.equal(found.videoTask, videoOnly);
assert.equal(found.scriptTask, oldScript);
assert.equal(found.scriptBusy, false);
// 关键词页刚提交出稿、还在转文字时，弹窗提示正在出稿
const running = {taskKey: "新批::w2", workId: "w2", radarFolder: "新批", mode: "script", step: "transcribing", files: {"视频": "新批/w2.mp4"}};
liveTaskMap.set(running.taskKey, running);
liveTaskList.push(running);
found = load()("w2", "");
assert.equal(found.scriptTask, null);
assert.equal(found.scriptBusy, true);
// 已下载页带着任务记录打开，同样能找到同一作品的稿
found = load()("新批::w1", "新批::w1");
assert.equal(found.scriptTask, oldScript);
// 弹窗每次打开都重新读稿，不沿用旧的缓存
const draftCode = html.slice(html.indexOf("  function renderPreviewDraft("), html.indexOf("  async function openVideoPreview("));
assert.match(draftCode, /liveFileTextCache\.delete\(draft\.path\)/);
assert.match(draftCode, /previewProgressInfo/);
""")
    def test_auto_frame_states_and_nav_counts(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const mediaCode = html.slice(html.indexOf("  function taskMedia("), html.indexOf("  function thumbImg(")) +
  html.slice(html.indexOf("  function thumbImg("), html.indexOf("  function renderVideoRow("));
const state = {tab:"keywords"};
const liveResult = {autoDownload:false, radarFolder:"batch"};
const livePoolResult = {autoDownload:false};
let task = null;
const thumbs = new Function("state", "liveResult", "livePoolResult", "getLiveTask", "escapeXml",
  mediaCode + "return renderVideoThumbs;"
)(state, liveResult, livePoolResult, () => task, String);
const work = {id:"w1",coverUrl:""};
assert.doesNotMatch(thumbs(work), /视频画面/);
liveResult.autoDownload = true;
assert.doesNotMatch(thumbs(work), /视频画面|排队中|下载中|下载失败/);
task = {step:"downloading",files:{}};
assert.doesNotMatch(thumbs(work), /视频画面|下载中/);
task = {step:"failed",files:{}};
assert.doesNotMatch(thumbs(work), /视频画面|下载失败|data-live-retry/);
task = {step:"paused",files:{}};
assert.doesNotMatch(thumbs(work), /视频画面|已暂停|data-live-retry/);
liveResult.autoDownload = false;
task = {step:"done",frameUrl:"/api/media/stream?ticket=frame",videoUrl:"/api/media/stream?ticket=video",files:{"视频":"batch/video.mp4"}};
assert.ok(thumbs(work).includes("/api/media/stream?ticket=frame"));
assert.match(thumbs(work), /视频画面/);
assert.match(thumbs(work), /data-preview-play="1"/);
task = {step:"done",frameUrl:"",videoUrl:"/api/media/stream?ticket=video",files:{"视频":"batch/video.mp4"}};
assert.match(thumbs(work), /data-empty="播放"/);
assert.match(thumbs(work), /data-preview-play="1"/);
assert.match(thumbs(work), /data-preview-video="w1" data-preview-cover="1"/);
task = {step:"done",frameUrl:"/api/media/stream?ticket=frame",videoUrl:"",files:{}};
assert.doesNotMatch(thumbs(work), /视频画面|data-preview-cover/);
assert.equal((thumbs(work).match(/class="v-thumb"/g) || []).length, 1);

const countCode = html.slice(html.indexOf("  function updateCounts() {"), html.indexOf("  function syncListControls("));
const els = new Map();
const $ = id => {
  if (!els.has(id)) els.set(id, {textContent:"",hidden:false,disabled:false,checked:false,indeterminate:false,inert:false,classList:{toggle(){},add(){},remove(){}}});
  return els.get(id);
};
const countState = {tab:"keywords",selectedIds:new Set()};
new Function("liveTaskList", "livePoolBloggers", "state", "$", "currentRows", "currentRowsBeforeShortFilter", "syncListControls", "tabSelectedIds",
  "setHtmlIfChanged", "selectionCountHtml", "syncPageSelectAll", "paginateRows", "splitShortRows", "currentPoolRowsBeforeShortFilter", "getKeywordFiltered",
  html.slice(html.indexOf("  function libraryHasScript("), html.indexOf("  function currentLibraryFilteredItems(")) + countCode + "return updateCounts;"
)(
  [{workId:"d",step:"downloading"},{workId:"failed",step:"failed"},{workId:"w1",step:"done"},{workId:"w1",step:"done"},{workId:"w2",step:"skipped"}], [], countState, $,
  () => [], () => [], () => {}, {keywords:new Set(), bloggers:new Set()},
  (el, value) => { el.innerHTML = value; }, () => "", () => {}, rows => ({rows}), rows => ({rows}), () => [], () => [],
)();
assert.equal($("nav-downloads-count").textContent, 1);
assert.equal($("nav-library-count").textContent, 2);
assert.match(html, /allActiveItems = liveTaskList\.filter\(t => !\["done", "skipped"\]\.includes\(t\.step\)\)/);
assert.match(html, /doneItems = downloadedLibraryItems\(\)/);
""")

    def test_stage_skip_error_train_rows_and_failed_last(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const els = new Map();
const $ = id => {
  if (!els.has(id)) els.set(id, {className:"", textContent:""});
  return els.get(id);
};
const stageCode = html.slice(html.indexOf("  function setSearchStageUI("), html.indexOf("  function showSearchErrorModal("));
const stages = new Function("$", stageCode + "return setSearchStageUI;")($);
stages(5, {autoRequested:false});
for (const i of [1,2,3]) assert.match($(`s-stage-${i}`).className, /done/);
assert.match($("s-stage-4").className, /skipped/);
assert.equal($("s-stage-4-text").textContent, "4. 确认下载");
assert.equal($("s-stage-4-skip").hidden, false);
assert.doesNotMatch($("s-stage-4").className, /done/);
assert.match($("s-stage-5").className, /active/);
stages(0, {autoRequested:true, errorStage:3});
assert.match($("s-stage-3").className, /error/);
assert.doesNotMatch($("s-stage-4").className, /done/);
assert.doesNotMatch($("s-stage-5").className, /done/);

const trainCode = html.slice(html.indexOf("  function autoTrainRows("), html.indexOf("  function currentPoolRowsBeforeShortFilter("));
const liveResult = {autoDownload:true};
const autoProgress = {tabName:"keywords", ids:["w1","w2","w3"], finished:false, showFailed:false};
const rows = [{id:"w1"},{id:"w2"},{id:"w3"}];
const train = new Function("liveResult", "livePoolResult", "autoProgress", "videoMedia", "autoScriptStage", trainCode + "return autoTrainRows;")(
  liveResult, {autoDownload:false}, autoProgress, row => ({downloaded:["w1","w3"].includes(row.id)}), () => "",
);
assert.deepEqual(train("keywords", rows).map(row => row.id), ["w1","w3"]);
autoProgress.finished = true;
assert.deepEqual(train("keywords", rows).map(row => row.id), ["w1","w3"]);
autoProgress.showFailed = true;
assert.deepEqual(train("keywords", rows).map(row => row.id), ["w2"]);
rows.push({id:"w4"});
assert.deepEqual(train("keywords", rows).map(row => row.id), ["w2","w4"]);
""")

    def test_pool_selection_survives_search_and_tabs_are_independent(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const currentCode = html.slice(html.indexOf("  function currentPoolSelection("), html.indexOf("  function poolAccount("));
const setCode = html.slice(html.indexOf("  function setPoolAccountSelected("), html.indexOf("  function updateCounts("));
const state = {poolSideTab:"search"};
const livePoolSelected = new Set();
const liveSearchSelected = new Set();
const liveAccountDirectory = new Map(["u1","u2","u3","p1"].map(id => [id,{username:id,nickname:id}]));
const run = new Function(
  "state", "livePoolSelected", "liveSearchSelected", "showToast", "liveAccountDirectory", "poolAccount", "resetPage", "renderBloggersTab",
  currentCode + setCode + "return {currentPoolSelection,setPoolAccountSelected};"
)(state, livePoolSelected, liveSearchSelected, () => { throw new Error("不能超过 100"); }, liveAccountDirectory,
  id => liveAccountDirectory.get(id), () => {}, () => {});
run.setPoolAccountSelected("u1", true, "search");
run.setPoolAccountSelected("u2", true, "search");
state.poolSideTab = "pool";
run.setPoolAccountSelected("p1", true, "pool");
assert.deepEqual([...livePoolSelected], ["p1"]);
assert.deepEqual([...liveSearchSelected], ["u1","u2"]);
state.poolSideTab = "search";
run.setPoolAccountSelected("u3", true, "search");
assert.deepEqual([...liveSearchSelected], ["u1","u2","u3"]);
assert.deepEqual([...livePoolSelected], ["p1"]);
assert.equal(run.currentPoolSelection(), liveSearchSelected);
""")

    def test_pagination_window_all_filters_and_custom_page_size(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
assert.doesNotMatch(html, /<select\b/);
const code = html.slice(html.indexOf("  function pageWindow("), html.indexOf("  function resetPage("));
const pageState = {keywords:{page:10,size:10}, library:{page:1,size:5}};
const mod = new Function("pageState", "openPageSize", code + "return {pageWindow,paginateRows,paginationHtml};")(pageState, "");
assert.deepEqual(mod.pageWindow(10, 20), [1,"gap",9,10,11,"gap",20]);
const page = mod.paginateRows(Array.from({length:95}, (_,i) => i + 1), "keywords");
assert.deepEqual(page.rows, [91,92,93,94,95]);
assert.equal(pageInfoText(mod.paginationHtml("keywords", 95)), "共 95 条，当前显示 91-95 条");
function pageInfoText(value) { return value.match(/<span>(共[^<]+)<\/span>/)[1]; }
assert.match(mod.paginationHtml("keywords", 95), /data-page-size-value="all"/);
assert.match(mod.paginationHtml("keywords", 95), /data-page-size-toggle="keywords"/);
assert.doesNotMatch(mod.paginationHtml("keywords", 95), /data-page-size-value="5"/);
assert.match(mod.paginationHtml("library", 48), /当前显示 1-5 条/);
assert.match(mod.paginationHtml("library", 48), /data-page-size-value="5"/);
""")

    def test_r2_empty_states_first_visit_and_library_sorting(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
assert.doesNotMatch(html, /library-topn-input/);
for (const id of ["library-empty", "library-toolbar", "library-select-all", "library-sort-seg", "dl-batch-script-btn"]) {
  assert.match(html, new RegExp(`id="${id}"`));
}
assert.match(html, /还没有下载好的视频/);
assert.match(html, /data-empty-goto="keywords"/);
assert.match(html, /data-empty-goto="bloggers"/);
assert.match(html, /\$\("pool-side-tabs"\)\.hidden = false/);
assert.match(html, /\$\("pool-settings"\)\.hidden = !firstPoolVisit && !centerSearch && selectedAccounts\.length === 0/);
assert.match(html, /\$\("pool-hero"\)\.hidden = !centerSearch/);
assert.match(html, /\$\("pool-primary-actions"\)\.hidden = isBlocklist \|\| \(!firstPoolVisit && selectedAccounts\.length === 0\)/);
const code = html.slice(html.indexOf("  function libraryHasScript("), html.indexOf("  function libraryItemStatus("));
const liveTaskList = [
  {taskKey:"a",workId:"a",step:"done",updatedAt:"2026-11-29",forward:2,files:{"视频":"a.mp4","普通话稿":"a.txt"}},
  {taskKey:"b",workId:"b",step:"done",updatedAt:"2026-11-30",forward:9,files:{"视频":"b.mp4"}},
  {taskKey:"c",workId:"c",step:"done",updatedAt:"2026-11-28",forward:5,files:{"视频":"c.mp4"}},
];
const state = {libraryFilter:"", librarySort:"downloaded"};
const mod = new Function("liveTaskList", "state", code + "return {currentLibraryFilteredItems,sortLibraryItems};")(liveTaskList, state);
assert.deepEqual(mod.currentLibraryFilteredItems().map(item => item.workId), ["b","a","c"]);
state.librarySort = "forward";
assert.deepEqual(mod.currentLibraryFilteredItems().map(item => item.workId), ["b","c","a"]);
state.libraryFilter = "video";
assert.deepEqual(mod.currentLibraryFilteredItems().map(item => item.workId), ["b","c"]);
state.libraryFilter = "script";
assert.deepEqual(mod.currentLibraryFilteredItems().map(item => item.workId), ["a"]);
""")

    def test_r2_row_layout_labels_and_library_toolbar(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const split = html.slice(html.indexOf("  function splitVideoText("), html.indexOf("  function computeMatchedKeywords("));
const content = html.slice(html.indexOf("  function keywordContent("), html.indexOf("  function fitVideoTags("));
const state = {keywords:["广州"]};
const liveResult = {keywords:["广州"]};
const render = new Function("liveResult", "state", "KW_COLOR_COUNT", "kwStyle", "escapeXml", "durationText", split + content + "return keywordContent;")(
  liveResult, state, 1, () => "", String, value => `${Math.floor(value/60)}分${value%60}秒`,
);
const withTitle = render({shortTitle:"广州中考指南", blogger:"示例机构示例讲师哦", date:"2026-11-30", desc:"长描述 #广州", tags:["#广州"], duration:297}, 1);
for (const label of ["标题", "作者", "描述", "标签", "时长"]) assert.match(withTitle, new RegExp(`<small>${label}</small>`));
assert.doesNotMatch(withTitle, /短标题/);
assert.match(withTitle, /tag-more/);
const noTitle = render({shortTitle:"", blogger:"作者", date:"2026-11-30", desc:"只有描述", tags:[], duration:30}, 1);
assert.doesNotMatch(noTitle, /<small>标题<\/small>/);
assert.match(noTitle, /no-title/);
for (const id of ["library-select-all", "library-sort-seg", "dl-batch-script-btn", "library-selected-count"]) {
  assert.match(html, new RegExp(`id="${id}"`));
}
for (const sort of ["downloaded", "forward", "fav", "like", "comment", "date"]) {
  assert.match(html, new RegExp(`data-library-sort="${sort}"`));
}
assert.match(html, /function submitLibraryScriptTasks\(/);
""")

    def test_previous_page_only_contains_preexisting_stopped_tasks_and_uses_plain_reasons(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const splitCode = html.slice(html.indexOf("  function isStoppedTask("), html.indexOf("  function taskErrorText("));
const errorCode = html.slice(html.indexOf("  function taskErrorText("), html.indexOf("  function renderDownloadsActiveActions("));
const oldStoppedTaskKeys = new Set(["old-paused", "old-failed", "retried"]);
const activeTaskKeysSeen = new Set(["retried", "ongoing"]);
const liveTaskList = [
  {taskKey:"old-paused",step:"paused"}, {taskKey:"old-failed",step:"failed"},
  {taskKey:"retried",step:"failed"}, {taskKey:"new-paused",step:"paused"},
  {taskKey:"ongoing",step:"transcribing"},
];
const mod = new Function("oldStoppedTaskKeys", "activeTaskKeysSeen", "liveTaskList", splitCode + errorCode + "return {stoppedTaskKeys,taskErrorText};")(
  oldStoppedTaskKeys, activeTaskKeysSeen, liveTaskList,
);
assert.deepEqual(mod.stoppedTaskKeys(true), ["old-paused", "old-failed"]);
assert.deepEqual(mod.stoppedTaskKeys(false), ["retried", "new-paused"]);
assert.equal(mod.taskErrorText({taskKey:"old-paused",step:"paused",error:"已暂停，点「全部开始」继续"}), "已暂停，点「全部继续」继续");
const reason = mod.taskErrorText({step:"failed", error:"没找到 FFmpeg。先运行 wxc.py tools setup，再运行 download wait"});
assert.equal(reason, "当时缺视频检查工具，点「重试」会先自动补装");
assert.doesNotMatch(reason, /wxc\.py|tools setup|download wait/);
""")

    def test_progress_reconcile_preserves_existing_rows_and_images(self):
        chrome = os.environ.get("CHROME_BIN") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if not Path(chrome).is_file():
            self.skipTest("本机没有 Chrome，无法执行真实浏览器节点保持测试")
        self.run_js(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {spawnSync} = require("node:child_process");
const html = fs.readFileSync(process.argv[1], "utf8");
const reconcile = html.slice(html.indexOf("  function reconcileList("), html.indexOf("  function showToast("));
const fitTags = html.slice(html.indexOf("  function fitVideoTags("), html.indexOf("  function keywordHitBadges("));
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wxc-r2-dom-"));
const file = path.join(dir, "index.html");
const page = `<!doctype html><body><div id="kw"></div><div id="pool"></div><div id="queue"></div><div id="library"></div><div class="kw-text-value" id="tagtest" style="width:160px"><span class="kw-tags">${"<span data-tag>#标签</span>".repeat(12)}</span><span class="tag-more" hidden></span></div><script>${reconcile}${fitTags}
fitVideoTags(document.getElementById("tagtest"));
const visibleTags = document.querySelectorAll("#tagtest [data-tag]:not([hidden])").length;
const more = document.querySelector("#tagtest .tag-more");
if (visibleTags >= 12 || more.hidden || more.textContent === "+0") document.body.dataset.result = "R2FAIL-tags";
for (const id of ["kw", "pool", "queue", "library"]) {
  const container = document.getElementById(id);
  container.innerHTML = '<div class="dl-empty-inline">empty</div>';
  const entry = {key:"w1", html:'<div class="video-row"><img src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E"><div class="v-main">1</div></div>', update: el => { el.querySelector('.v-main').textContent = 'changed'; }};
  reconcileList(container, [entry]);
  if (container.querySelector(".dl-empty-inline")) document.body.dataset.result = "R2FAIL-empty-" + id;
  const row = container.firstElementChild;
  const image = row.querySelector("img");
  for (let index = 0; index < 10; index++) reconcileList(container, [entry]);
  if (container.firstElementChild !== row || container.querySelector("img") !== image) {
    document.body.dataset.result = "R2FAIL-" + id;
  }
  reconcileList(container, [entry, {key:"w2", html:'<div class="video-row"><img src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E"></div>'}]);
  const second = container.children[1];
  for (let index = 0; index < 10; index++) reconcileList(container, [entry, {key:"w2", html:'<div class="video-row"><img src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E"></div>'}]);
  if (container.children[1] !== second) document.body.dataset.result = "R2FAIL-new-" + id;
}
if (!document.body.dataset.result) document.body.dataset.result = "R2PASS";
</script>`;
fs.writeFileSync(file, page);
const chrome = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const result = spawnSync(chrome, ["--headless=new", "--disable-gpu", "--no-first-run", "--dump-dom", "--virtual-time-budget=1000", "file://" + file], {encoding:"utf8", timeout:20000});
assert.equal(result.status, 0, result.stderr);
assert.match(result.stdout, /data-result="R2PASS"/, result.stdout + result.stderr);
""")

    def test_queue_controls_and_collapsible_auto_progress(self):
        self.run_js(r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
assert.match(html, /id="resume-all-tasks-btn"[^>]*title="全部开始"[^>]*disabled/);
assert.match(html, /id="pause-all-tasks-btn"[^>]*title="全部暂停"[^>]*disabled/);
assert.match(html, /resume-all-tasks-btn[\s\S]*?<span>全部开始<\/span>/);
assert.match(html, /pause-all-tasks-btn[\s\S]*?<span>全部暂停<\/span>/);
assert.match(html, /下完会自动恢复上网设置/);
for (const id of ["search-restart-wechat-btn", "search-clear-cache-btn"]) {
  const tag = html.match(new RegExp(`<button[^>]*id="${id}"[^>]*>`))[0];
  assert.doesNotMatch(tag, /hidden/);
}
assert.doesNotMatch(html, /id="search-reopened-btn"|我已重开|WECHAT_CACHE_CLEAR_WAIT_SECONDS/);
assert.match(html, /search-restart-wechat-btn[\s\S]*search-clear-cache-btn/);
assert.match(html, /Mac：点「帮我重开微信」或按 ⌘Q/);
assert.match(html, /打开视频号随便点开一条视频，连上会自动往下走/);
assert.match(html, /id="back-to-top"/);
const statsCode = html.slice(html.indexOf("  function parallelDownloadSeconds("), html.indexOf("  function formatAutoSize(")) +
  html.slice(html.indexOf("  function autoTaskStats("), html.indexOf("  function updateAutoProgressState("));
const code = html.slice(html.indexOf("  function renderAutoDownloadProgress()"), html.indexOf("  function applyLiveTasksPayload("));
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {hidden:false, textContent:"", title:"", style:{}, classList:{toggle(name, value) { this[name] = value; }}});
  return elements.get(id);
};
const autoProgress = {radarFolder:"批次A", ids:["w1", "w2"], secondsPerItem:10, startedAt:Date.now(), collapsed:false, modalOpen:false};
const liveTaskMap = new Map([
  ["批次A::w1", {step:"done",files:{"视频":"batch/w1.mp4"}}],
  ["批次A::w2", {step:"downloading",files:{}}],
]);
const render = new Function("autoProgress", "liveTaskMap", "$", "formatAutoRemaining", "updateAutoProgressState", "renderAutoDownloadModal", "document", statsCode + code + "return renderAutoDownloadProgress;")(
  autoProgress, liveTaskMap, $, seconds => "约剩 1 分钟", () => {}, () => {}, {body:{classList:{toggle(){}}}},
);
render();
assert.equal($("auto-download-progress").hidden, false);
assert.match($("auto-download-progress-text").textContent, /正在下载 1\/2/);
assert.equal($("auto-download-progress-count").textContent, 1);
autoProgress.collapsed = true;
render();
assert.equal($("auto-download-progress").classList.collapsed, true);
assert.equal($("auto-download-progress-link").title, "打开下载进度");
""")


class BlocklistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.state_dir = self.root / "state"
        self.mat_dir = self.root / "materials"

    def _make_app(self, key=""):
        suffix = f"-{key}" if key else ""
        return workbench.Workbench(
            self.root / f"state{suffix}" if key else self.state_dir,
            confirm=mock.Mock(return_value=True),
            default_material_root=self.root / f"materials{suffix}" if key else self.mat_dir,
            async_version_check=False,
            download_pause_seconds=0.0,
        )

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def request(path, token="", data=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{'POST' if data is not None else 'GET'} {path} HTTP/1.1\r\n" + "".join(
                f"{key}: {value}\r\n" for key, value in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp

        self.assertEqual(request("/api/pair/request", data={})[0], 200)
        token = request("/api/pair", data={"code": app.pair_request["code"]})[1]["token"]
        return lambda route, data=None: request(route, token=token, data=data)

    @staticmethod
    def _work(wid, username, nickname):
        return {
            "作品ID": wid, "发布时间": "2026-12-01T12:00:00+08:00", "发布日期": "2026-12-01",
            "博主": nickname, "博主username": username, "封面标题": "测试标题",
            "封面标题来源": "平台短标题", "视频描述": "广州小升初测试", "时长秒": 60,
            "数据": {"点赞": 3, "评论": 2, "转发": 5, "红心": 4, "抓取时间": "2026-12-03T12:00:00+08:00"},
            "命中关键词": ["广州小升初"], "话题": ["#广州小升初"],
        }

    def _result(self, works):
        return {
            "模式": "选题雷达", "搜索关键词": ["广州小升初"], "来源": "离线模拟",
            "范围": "全部", "主排序": "forward", "抓取时间": "2026-12-03T12:00:00+08:00",
            "各关键词统计": [], "提醒": "", "停止原因": "limit", "不完整原因": [],
            "作品": {work["作品ID"]: work for work in works},
        }

    def test_s2_s3_s5_local_fields_and_pool_exclusion(self):
        app = self._make_app()
        req = self._pair(app)
        self.assertEqual(req("/api/pool/add", {"username": "u1", "nickname": "矩阵一号", "note": "旧备注"})[0], 200)
        status, added_body = req("/api/blocklist/add", {
            "username": "u1", "nickname": "矩阵一号", "auth": "不应保存",
            "bio": "微信联系 v123456", "headUrl": "https://qpic.cn/avatar-secret",
            "signature": "不应保存", "contact": "v123456",
        })
        self.assertEqual(status, 200)
        self.assertTrue(added_body["removedFromPool"])
        self.assertEqual(added_body["bloggers"], [])
        self.assertEqual(len(added_body["blockedAccounts"]), 1)
        self.assertNotIn("needsPoolDecision", added_body)
        raw = (self.state_dir / "屏蔽名单.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        entry = data["账号"]["u1"]
        self.assertEqual(set(entry), {"username", "昵称", "头像", "加入时间"})
        self.assertNotIn("v123456", raw)
        self.assertNotIn("avatar-secret", raw)
        self.assertNotIn("signature", raw)

        avatar_key = hashlib.sha256(b"u1").hexdigest()
        app.avatars.folder.mkdir(parents=True, exist_ok=True)
        app.avatars._path(avatar_key).write_bytes(b"\x89PNG\r\n\x1a\nmock")
        added = app.add_blocked_account({"username": "u1", "nickname": "矩阵一号"})["added"]
        self.assertEqual(added["avatar"], avatar_key)
        app2 = self._make_app()
        restored = app2.list_blocklist()["blockedAccounts"]
        self.assertEqual(restored[0]["username"], "u1")
        self.assertTrue(restored[0]["avatarUrl"].startswith("/api/pool/avatar?"))

        status, removed = req("/api/blocklist/remove", {"username": "u1"})
        self.assertEqual(status, 200)
        self.assertTrue(removed["removed"])
        self.assertEqual(removed["blockedAccounts"], [])
        self.assertEqual(app.list_pool()["bloggers"], [])

        status, non_pool = req("/api/blocklist/add", {"username": "u2", "nickname": "池外账号"})
        self.assertEqual(status, 200)
        self.assertFalse(non_pool["removedFromPool"])
        self.assertEqual(non_pool["bloggers"], [])
        self.assertEqual(non_pool["blockedAccounts"][0]["username"], "u2")

    def test_s6_s7_move_to_pool_and_legacy_overlap(self):
        app = self._make_app()
        app.block_store().add("u1", "重叠账号")
        app.pool_store().add("u1", "重叠账号", note="旧备注")
        app.pool_store().add("u2", "正常博主")

        listed = app.list_pool()
        self.assertEqual([item["username"] for item in listed["bloggers"]], ["u2"])
        self.assertEqual(app.blocked_usernames(), {"u1"})
        offered = app.offer_pool_refresh("owner", {})
        self.assertEqual(offered["bloggerCount"], 1)
        self.assertEqual(app.pool_consent["owner"][1][0], ["u2"])

        moved = app.add_pool_blogger({"username": "u1", "nickname": "重叠账号", "note": ""})
        self.assertTrue(moved["removedFromBlocklist"])
        self.assertEqual(moved["blockedAccounts"], [])
        self.assertEqual({item["username"] for item in moved["bloggers"]}, {"u1", "u2"})
        moved_entry = next(item for item in moved["bloggers"] if item["username"] == "u1")
        self.assertEqual(moved_entry["note"], "")
        offered = app.offer_pool_refresh("owner", {})
        self.assertEqual(offered["bloggerCount"], 2)
        self.assertIn("u1", app.pool_consent["owner"][1][0])

        blocked = app.add_blocked_account({"username": "u1", "nickname": "重叠账号"})
        self.assertTrue(blocked["removedFromPool"])
        self.assertEqual([item["username"] for item in blocked["bloggers"]], ["u2"])
        self.assertEqual(app.blocked_usernames(), {"u1"})
        app.offer_pool_refresh("owner", {})
        self.assertNotIn("u1", app.pool_consent["owner"][1][0])

    def test_r3_s4_old_selection_revalidated_at_offer_and_start(self):
        app = self._make_app()
        app.add_pool_blogger({"username": "u1", "nickname": "甲"})
        app.add_pool_blogger({"username": "u2", "nickname": "乙"})
        offer = app.offer_pool_refresh("owner", {
            "usernames": ["u1", "u2"], "days": 30, "sort": "forward",
        })
        self.assertEqual(offer["usernames"], ["u1", "u2"])

        # 确认框已打开后，另一页屏蔽甲；真正开始时只能保留乙。
        app.add_blocked_account({"username": "u1", "nickname": "甲"})
        with mock.patch.object(app, "_run_search_job", side_effect=lambda job, auto: job.done.set()) as run:
            started = app.start_pool_refresh("owner", {"ticket": offer["ticket"], "agreed": True})
            job = app.jobs[started["id"]]
            self.assertTrue(job.done.wait(5))
        self.assertEqual(started["usernames"], ["u2"])
        self.assertEqual(job.parameters[0], ["u2"])
        self.assertIn("1 位账号", started["notice"])
        run.assert_called_once()

        # 旧勾选在准备阶段就按当前池过滤，正常账号仍可继续。
        stale_offer = app.offer_pool_refresh("owner", {
            "usernames": ["u1", "u2"], "days": 30, "sort": "forward",
        })
        self.assertEqual(stale_offer["usernames"], ["u2"])
        self.assertEqual(stale_offer["bloggerCount"], 1)
        self.assertIn("1 位账号", stale_offer["notice"])

    def test_r3_s4_only_invalid_selection_never_starts(self):
        app = self._make_app()
        app.add_pool_blogger({"username": "u1", "nickname": "甲"})
        offer = app.offer_pool_refresh("owner", {"usernames": ["u1"], "days": 30})
        app.add_blocked_account({"username": "u1", "nickname": "甲"})
        with mock.patch.object(app, "_run_search_job") as run:
            with self.assertRaises(workbench.RequestError) as caught:
                app.start_pool_refresh("owner", {"ticket": offer["ticket"], "agreed": True})
            self.assertEqual(caught.exception.status, 409)
            self.assertIn("没有开始拉取", str(caught.exception))
            run.assert_not_called()
            self.assertEqual(app.jobs, {})
            self.assertEqual(app.pool_consent, {})

        with self.assertRaises(workbench.RequestError) as caught:
            app.offer_pool_refresh("owner", {"usernames": ["u1"], "days": 30})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(app.pool_consent, {})
        self.assertEqual(app.jobs, {})

    def test_r3_stale_pool_read_cannot_delete_recent_move_and_unblock_cleans_overlap(self):
        app_a = self._make_app()
        app_b = self._make_app()
        app_a.block_store().add("u1", "甲", avatar="avatar-a", added_at="2026-01-01T00:00:00")
        app_a.pool_store().add("u1", "甲", note="旧备注", added_at="2025-12-01T00:00:00")
        stale_store = storage.BlocklistStore(self.state_dir)
        real_usernames = stale_store.usernames
        captured = threading.Event()
        release = threading.Event()
        calls = []
        result = {}

        def stale_usernames():
            snapshot = real_usernames()
            calls.append(snapshot)
            if len(calls) == 1:
                captured.set()
                if not release.wait(5):
                    raise RuntimeError("测试等待超时")
            return snapshot

        def read_pool():
            try:
                result["listed"] = app_a.list_pool()
            except Exception as err:  # 测试线程必须原样带回主线程
                result["error"] = err

        move_result = {}

        def move_to_pool():
            try:
                move_result["moved"] = app_b.add_pool_blogger({"username": "u1", "nickname": "甲", "note": ""})
            except Exception as err:
                move_result["error"] = err

        with mock.patch.object(app_a, "block_store", return_value=stale_store), \
                mock.patch.object(stale_store, "usernames", side_effect=stale_usernames):
            thread = threading.Thread(target=read_pool)
            thread.start()
            self.assertTrue(captured.wait(5))
            writer_thread = threading.Thread(target=move_to_pool)
            writer_thread.start()
            release.set()
            thread.join(5)
            writer_thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(writer_thread.is_alive())
        self.assertNotIn("error", result)
        self.assertNotIn("error", move_result)
        self.assertTrue(move_result["moved"]["removedFromBlocklist"])
        self.assertEqual(app_a.blocked_usernames(), set())
        self.assertEqual([item["username"] for item in app_a.pool_store().list_bloggers()], ["u1"])
        self.assertEqual(app_a.pool_store().list_bloggers()[0]["note"], "")

        overlap = self._make_app("old-unblock")
        overlap.pool_store().add("u1", "甲", note="旧备注", added_at="2026-01-01T00:00:00")
        overlap.block_store().add("u1", "甲", added_at="2026-01-02T00:00:00")
        overlap.remove_blocked_account({"username": "u1"})
        self.assertEqual(overlap.pool_store().list_bloggers(), [])
        self.assertEqual(overlap.block_store().list_accounts(), [])

    def test_r3_transfer_failures_preserve_records_and_restart_recovery(self):
        real_atomic = storage.atomic_write_json
        for direction in ("block", "pool"):
            for case in ("source_remove", "target_write", "rollback_and_restart"):
                with self.subTest(direction=direction, case=case):
                    key = f"failure-{direction}-{case}"
                    app = self._make_app(key)
                    pool = app.pool_store()
                    block = app.block_store()
                    pool.add("u0", "正常一", added_at="2026-01-04T00:00:00")
                    pool.add("u2", "正常二", added_at="2026-01-02T00:00:00")
                    block.add("b0", "既有屏蔽", avatar="b0-avatar", added_at="2026-01-03T00:00:00")
                    if direction == "block":
                        pool.add("u1", "甲", auth="原认证", note="原备注", added_at="2026-01-01T00:00:00")
                        block.add("u1", "旧屏蔽甲", avatar="", added_at="2025-12-01T00:00:00")
                        avatar_key = hashlib.sha256(b"u1").hexdigest()
                        app.avatars.folder.mkdir(parents=True, exist_ok=True)
                        app.avatars._path(avatar_key).write_bytes(b"\x89PNG\r\n\x1a\nmock")
                        source_file, target_file = pool.file_path, block.file_path
                        operation = lambda: app.add_blocked_account({"username": "u1", "nickname": "甲"})
                    else:
                        block.add("u1", "甲", avatar="u1-avatar", added_at="2026-01-01T00:00:00")
                        source_file, target_file = block.file_path, pool.file_path
                        operation = lambda: app.add_pool_blogger({"username": "u1", "nickname": "甲", "note": ""})
                    before_pool = pool.list_bloggers()
                    before_block = block.list_accounts()
                    target_writes = []

                    def flaky_atomic(path, data):
                        path = Path(path)
                        if case == "target_write" and path == target_file:
                            raise OSError("模拟目标写入失败")
                        if case == "source_remove" and path == source_file:
                            raise OSError("模拟源删除失败")
                        if case == "rollback_and_restart":
                            if path == source_file:
                                raise OSError("模拟源删除失败")
                            if path == target_file:
                                target_writes.append(path)
                                if len(target_writes) >= 2:
                                    raise OSError("模拟恢复也失败")
                        return real_atomic(path, data)

                    with mock.patch.object(storage, "atomic_write_json", side_effect=flaky_atomic):
                        with self.assertRaises(workbench.RequestError):
                            operation()
                        if case == "rollback_and_restart":
                            self.assertTrue((app.state_dir / app._account_transfer_filename).is_file())
                            remaining = [item["username"] for item in pool.list_bloggers() + block.list_accounts()]
                            self.assertIn("u1", remaining)
                        else:
                            self.assertEqual(pool.list_bloggers(), before_pool)
                            self.assertEqual(block.list_accounts(), before_block)
                            self.assertFalse((app.state_dir / app._account_transfer_filename).exists())

                    reopened = self._make_app(key)
                    reopened.list_blocklist()
                    self.assertEqual(pool.list_bloggers(), before_pool)
                    self.assertEqual(block.list_accounts(), before_block)
                    self.assertFalse((app.state_dir / app._account_transfer_filename).exists())
                    if direction == "block":
                        restored = next(item for item in pool.list_bloggers() if item["username"] == "u1")
                        self.assertEqual(restored["note"], "原备注")
                        self.assertEqual(restored["addedAt"], "2026-01-01T00:00:00")
                        restored_block = next(item for item in block.list_accounts() if item["username"] == "u1")
                        self.assertEqual(restored_block["nickname"], "旧屏蔽甲")
                        self.assertEqual(restored_block["avatar"], "")
                        self.assertEqual(restored_block["addedAt"], "2025-12-01T00:00:00")
                    else:
                        restored = next(item for item in block.list_accounts() if item["username"] == "u1")
                        self.assertEqual(restored["avatar"], "u1-avatar")
                        self.assertEqual(restored["addedAt"], "2026-01-01T00:00:00")

    def test_r3_cleanup_failure_keeps_normal_pool_available(self):
        app = self._make_app()
        pool = app.pool_store()
        pool.add("u1", "正常博主", added_at="2026-01-02T00:00:00")
        pool.add("u2", "旧重叠", note="旧备注", added_at="2026-01-01T00:00:00")
        app.block_store().add("u2", "旧重叠", added_at="2026-01-03T00:00:00")
        real_atomic = storage.atomic_write_json

        def read_only_pool(path, data):
            if Path(path) == pool.file_path:
                raise OSError("模拟池文件只读")
            return real_atomic(path, data)

        with mock.patch.object(storage, "atomic_write_json", side_effect=read_only_pool):
            listed = app.list_pool()
            self.assertEqual([item["username"] for item in listed["bloggers"]], ["u1"])
            self.assertIn("其他博主可正常使用", listed["notice"])
            offer = app.offer_pool_refresh("owner", {"usernames": ["u1", "u2"], "days": 30})
            self.assertEqual(offer["usernames"], ["u1"])
            self.assertIn("其他博主可正常使用", offer["notice"])
            with mock.patch.object(app, "_run_search_job", side_effect=lambda job, auto: job.done.set()):
                started = app.start_pool_refresh("owner", {"ticket": offer["ticket"], "agreed": True})
                job = app.jobs[started["id"]]
                self.assertTrue(job.done.wait(5))
            self.assertEqual(job.parameters[0], ["u1"])

        reopened = self._make_app()
        cleaned = reopened.list_pool()
        self.assertEqual([item["username"] for item in cleaned["bloggers"]], ["u1"])
        self.assertEqual([item["username"] for item in pool.list_bloggers()], ["u1"])

    def test_r4_search_and_pool_sources_have_distinct_membership_rules(self):
        app = self._make_app()
        with mock.patch.object(app, "_run_search_job", side_effect=lambda job, auto: job.done.set()):
            # 搜博主卡片单选：未入池但未屏蔽，可以直接拉。
            single = app.offer_pool_refresh("owner", {
                "source": "search", "usernames": ["u1"], "names": {"u1": "甲"}, "days": 30,
            })
            self.assertEqual(single["usernames"], ["u1"])
            started = app.start_pool_refresh("owner", {"ticket": single["ticket"], "agreed": True})
            job = app.jobs[started["id"]]
            self.assertTrue(job.done.wait(5))
            self.assertEqual(job.parameters[0], ["u1"])

            # 搜博主多选：乙随后被屏蔽，最终任务只接收甲。
            multiple = app.offer_pool_refresh("owner", {
                "source": "search", "usernames": ["u1", "u2"],
                "names": {"u1": "甲", "u2": "乙"}, "days": 30,
            })
            app.add_blocked_account({"username": "u2", "nickname": "乙"})
            started = app.start_pool_refresh("owner", {"ticket": multiple["ticket"], "agreed": True})
            job = app.jobs[started["id"]]
            self.assertTrue(job.done.wait(5))
            self.assertEqual(job.parameters[0], ["u1"])
            self.assertIn("已被屏蔽", started["notice"])

            # 池内来源仍要求当前成员；搜博主来源则只检查屏蔽状态。
            with self.assertRaises(workbench.RequestError):
                app.offer_pool_refresh("owner", {"source": "pool", "usernames": ["u3"], "days": 30})
            app.add_pool_blogger({"username": "u3", "nickname": "丙"})
            pooled = app.offer_pool_refresh("owner", {"source": "pool", "usernames": ["u3"], "days": 30})
            self.assertEqual(pooled["usernames"], ["u3"])
            app.add_blocked_account({"username": "u1", "nickname": "甲"})
            with self.assertRaises(workbench.RequestError) as caught:
                app.offer_pool_refresh("owner", {"source": "search", "usernames": ["u1"], "days": 30})
            self.assertIn("已被屏蔽", str(caught.exception))

    def test_r4_final_recheck_closes_gap_before_job_acceptance(self):
        for selected in (["u1", "u2"], ["u1"]):
            with self.subTest(selected=selected):
                key = f"final-{len(selected)}"
                app_a = self._make_app(key)
                app_b = self._make_app(key)
                for username in selected:
                    app_a.pool_store().add(username, username)
                offer = app_a.offer_pool_refresh("owner", {
                    "source": "pool", "usernames": selected, "days": 30,
                })
                real_read = app_a._pool_bloggers_with_notice
                captured = threading.Event()
                release = threading.Event()
                result = {}

                def paused_read(*args, **kwargs):
                    snapshot = real_read(*args, **kwargs)
                    captured.set()
                    if not release.wait(5):
                        raise RuntimeError("测试等待超时")
                    return snapshot

                def start():
                    try:
                        with mock.patch.object(app_a, "_run_search_job", side_effect=lambda job, auto: job.done.set()):
                            result["started"] = app_a.start_pool_refresh(
                                "owner", {"ticket": offer["ticket"], "agreed": True},
                            )
                            if "started" in result:
                                job = app_a.jobs[result["started"]["id"]]
                                result["parameters"] = job.parameters
                                job.done.wait(5)
                    except Exception as err:
                        result["error"] = err

                with mock.patch.object(app_a, "_pool_bloggers_with_notice", side_effect=paused_read):
                    thread = threading.Thread(target=start)
                    thread.start()
                    self.assertTrue(captured.wait(5))
                    app_b.add_blocked_account({"username": "u1", "nickname": "甲"})
                    release.set()
                    thread.join(5)
                self.assertFalse(thread.is_alive())
                if len(selected) == 2:
                    self.assertNotIn("error", result)
                    self.assertEqual(result["started"]["usernames"], ["u2"])
                    self.assertEqual(result["parameters"][0], ["u2"])
                else:
                    self.assertIsInstance(result.get("error"), workbench.RequestError)
                    self.assertEqual(result["error"].status, 409)
                    self.assertEqual(app_a.jobs, {})

    def test_r4_stale_unblock_card_preserves_new_pool_member(self):
        app_a = self._make_app()
        app_b = self._make_app()
        app_a.block_store().add("u1", "甲", added_at="2026-01-01T00:00:00")
        app_b.add_pool_blogger({"username": "u1", "nickname": "甲", "note": "新备注"})
        removed = app_a.remove_blocked_account({"username": "u1"})
        self.assertFalse(removed["removed"])
        pooled = app_a.pool_store().list_bloggers()
        self.assertEqual(len(pooled), 1)
        self.assertEqual(pooled[0]["note"], "新备注")
        self.assertEqual(app_a.blocked_usernames(), set())

        old = self._make_app("true-old-overlap")
        old.pool_store().add("u1", "甲", note="旧备注")
        old.block_store().add("u1", "甲")
        removed = old.remove_blocked_account({"username": "u1"})
        self.assertTrue(removed["removed"])
        self.assertEqual(old.pool_store().list_bloggers(), [])
        self.assertEqual(old.block_store().list_accounts(), [])

    def test_r4_transfer_pins_one_material_root_across_directory_switch(self):
        real_atomic = workbench.atomic_write_json
        for direction in ("block", "pool"):
            for failure in (False, True):
                with self.subTest(direction=direction, failure=failure):
                    key = f"switch-{direction}-{failure}"
                    app = self._make_app(key)
                    old_root = app.material_dir()
                    new_root = (self.root / f"new-{key}").resolve()
                    old_pool = storage.PoolStore(old_root)
                    new_pool = storage.PoolStore(new_root)
                    old_pool.add("u1", "甲", note="旧目录备注", added_at="2026-01-01T00:00:00")
                    new_pool.add("u1", "甲", note="新目录备注", added_at="2026-01-02T00:00:00")
                    if direction == "pool":
                        app.block_store().add("u1", "甲", avatar="avatar-old", added_at="2026-01-03T00:00:00")
                    before_old = old_pool.list_bloggers()
                    before_new = new_pool.list_bloggers()
                    journal = app.state_dir / app._account_transfer_filename
                    switched = []

                    def switch_and_maybe_fail(path, data):
                        if Path(path) == journal and isinstance(data, dict):
                            if data.get("状态") == "prepared" and not switched:
                                app.set_material_dir(str(new_root))
                                switched.append(new_root)
                            if failure and data.get("状态") == "committed":
                                raise OSError("模拟完成标记失败")
                        return real_atomic(path, data)

                    with mock.patch.object(workbench, "atomic_write_json", side_effect=switch_and_maybe_fail):
                        if failure:
                            with self.assertRaises(workbench.RequestError):
                                if direction == "block":
                                    app.add_blocked_account({"username": "u1", "nickname": "甲"})
                                else:
                                    app.add_pool_blogger({"username": "u1", "nickname": "甲", "note": "转移备注"})
                        elif direction == "block":
                            app.add_blocked_account({"username": "u1", "nickname": "甲"})
                        else:
                            app.add_pool_blogger({"username": "u1", "nickname": "甲", "note": "转移备注"})
                    self.assertEqual(switched, [new_root])
                    self.assertEqual(new_pool.list_bloggers(), before_new)
                    if failure:
                        self.assertEqual(old_pool.list_bloggers(), before_old)
                        self.assertEqual(app.blocked_usernames(), {"u1"} if direction == "pool" else set())
                    elif direction == "block":
                        self.assertNotIn("u1", [item["username"] for item in old_pool.list_bloggers()])
                        self.assertIn("u1", app.blocked_usernames())
                    else:
                        moved = next(item for item in old_pool.list_bloggers() if item["username"] == "u1")
                        self.assertEqual(moved["note"], "转移备注")
                        self.assertNotIn("u1", app.blocked_usernames())
                    self.assertEqual(app.material_dir(), new_root)

    def test_r4_pending_rollback_keeps_block_effective_and_restores_tie_order(self):
        from openpyxl import load_workbook

        app = self._make_app("pending-shield")
        app.block_store().add("u1", "甲", avatar="avatar-a", added_at="2026-01-01T00:00:00")
        app.pool_store().add("u2", "正常乙", added_at="2026-01-02T00:00:00")
        owner = "owner"
        job = workbench.Search(owner, (), blocked_usernames=app.blocked_usernames)
        job.result = self._result([
            self._work("w1", "u1", "甲"), self._work("w2", "u2", "正常乙"),
        ])
        job.done.set()
        app.jobs[job.id] = job
        real_journal_write = workbench.atomic_write_json
        real_storage_write = storage.atomic_write_json
        block_writes = []

        def fail_commit(path, data):
            if isinstance(data, dict) and data.get("状态") == "committed":
                raise OSError("模拟完成标记失败")
            return real_journal_write(path, data)

        def fail_block_restore(path, data):
            if Path(path) == app.block_store().file_path:
                block_writes.append(path)
                if len(block_writes) >= 2:
                    raise OSError("模拟屏蔽恢复持续失败")
            return real_storage_write(path, data)

        with mock.patch.object(workbench, "atomic_write_json", side_effect=fail_commit), \
                mock.patch.object(storage, "atomic_write_json", side_effect=fail_block_restore):
            with self.assertRaises(workbench.RequestError):
                app.add_pool_blogger({"username": "u1", "nickname": "甲", "note": ""})
            self.assertIn("u1", app.blocked_usernames())
            snapshot = job.snapshot()
            self.assertEqual([row["id"] for row in snapshot["rows"]], ["w2"])
            exported = app.export(owner, {"id": job.id, "ids": ["w2"], "sort": "forward"})
            book = load_workbook(io.BytesIO(exported), read_only=True)
            for sheet_name in ("按转发量", "按发布日期"):
                rows = list(book[sheet_name].values)
                self.assertEqual([row[12] for row in rows[1:]], ["w2"])
            book.close()
            offer = app.offer_pool_refresh(owner, {
                "source": "pool", "usernames": ["u1", "u2"], "days": 30,
            })
            self.assertEqual(offer["usernames"], ["u2"])
            with mock.patch.object(app, "_run_search_job", side_effect=lambda job, auto: job.done.set()):
                started = app.start_pool_refresh(owner, {"ticket": offer["ticket"], "agreed": True})
                pull_job = app.jobs[started["id"]]
                self.assertTrue(pull_job.done.wait(5))
            self.assertEqual(pull_job.parameters[0], ["u2"])
            listed = app.list_pool()
            self.assertEqual([item["username"] for item in listed["bloggers"]], ["u2"])

        reopened = self._make_app("pending-shield")
        reopened.list_blocklist()
        self.assertIn("u1", reopened.blocked_usernames())
        self.assertNotIn("u1", [item["username"] for item in reopened.pool_store().list_bloggers()])
        self.assertIn("u2", [item["username"] for item in reopened.pool_store().list_bloggers()])

        for direction in ("block", "pool"):
            with self.subTest(order_direction=direction):
                tied = self._make_app(f"tie-{direction}")
                same_time = "2026-01-01T00:00:00"
                if direction == "block":
                    tied.pool_store().add("u1", "甲", added_at=same_time)
                    tied.pool_store().add("u2", "乙", added_at=same_time)
                    tied.block_store().add("b1", "既有甲", added_at=same_time)
                    tied.block_store().add("b2", "既有乙", added_at=same_time)
                    operation = lambda: tied.add_blocked_account({"username": "u1", "nickname": "甲"})
                else:
                    tied.block_store().add("u1", "甲", added_at=same_time)
                    tied.block_store().add("u2", "乙", added_at=same_time)
                    tied.pool_store().add("p1", "池甲", added_at=same_time)
                    tied.pool_store().add("p2", "池乙", added_at=same_time)
                    operation = lambda: tied.add_pool_blogger({"username": "u1", "nickname": "甲", "note": ""})
                before_pool = tied.pool_store().list_bloggers()
                before_block = tied.block_store().list_accounts()
                with mock.patch.object(workbench, "atomic_write_json", side_effect=fail_commit):
                    with self.assertRaises(workbench.RequestError):
                        operation()
                self.assertEqual(tied.pool_store().list_bloggers(), before_pool)
                self.assertEqual(tied.block_store().list_accounts(), before_block)

    def test_r4_dead_writer_locks_recover_immediately_and_live_writer_still_blocks(self):
        app = self._make_app("process-lock")
        block = app.block_store()
        pool = app.pool_store()
        block.add("u1", "甲", avatar="avatar-a", added_at="2026-01-01T00:00:00")
        pool.add("u2", "正常乙", added_at="2026-01-02T00:00:00")
        source_original = block.list_accounts()[0]
        journal = {
            "版本": 1, "状态": "prepared", "账号": "u1", "素材目录": str(app.material_dir()),
            "源名单": "block", "源原记录": source_original, "目标原记录": None,
            "源原顺序": ["u1"], "目标原顺序": ["u2"],
        }
        workbench.atomic_write_json(app.state_dir / app._account_transfer_filename, journal)
        pool.add("u1", "甲", note="未完成副本")
        block.remove("u1")

        script = r'''
import os, sys, time
from pathlib import Path
helper = Path(sys.argv[1])
sys.path[:0] = [str(helper), str(helper.parent / "common")]
import account_lock as os_lock
account_path = Path(sys.argv[2])
block_path = Path(sys.argv[3])
mode = sys.argv[4]
ready = Path(sys.argv[5])
if mode == "crash":
    with os_lock.lock(account_path):
        with os_lock.lock(block_path):
            os._exit(9)
else:
    with os_lock.lock(account_path):
        ready.write_text("ready", encoding="utf-8")
        time.sleep(1.2)
'''
        helper = HELPER
        args = [sys.executable, "-c", script, str(helper)]
        account_lock = app.state_dir / app._account_lock_filename
        block_lock = block.lock_path
        ready = self.root / "live-lock-ready"
        proc = subprocess.Popen(
            args + [str(account_lock), str(block_lock), "crash", str(ready)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            self.assertEqual(proc.wait(timeout=5), 9)
            self.assertTrue(account_lock.is_file())
            self.assertTrue(block_lock.is_file())
            started = time.monotonic()
            reopened = self._make_app("process-lock")
            listed = reopened.list_pool()
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 4)
            self.assertEqual([item["username"] for item in listed["bloggers"]], ["u2"])
            self.assertEqual(block.list_accounts(), [source_original])
            self.assertNotIn("u1", [item["username"] for item in pool.list_bloggers()])
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

        proc = subprocess.Popen(
            args + [str(account_lock), str(block_lock), "live", str(ready)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 5
            while not ready.is_file() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.is_file())
            started = time.monotonic()
            with workbench.account_lock.lock(account_lock, timeout=5):
                pass
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 0.6)
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_r5_effective_block_snapshot_stays_consistent_during_recovery(self):
        for kind in ("keyword", "accounts", "excel", "auto"):
            with self.subTest(kind=kind):
                self._assert_effective_block_interleaving(kind, "pending")

    def test_r6_empty_snapshots_cannot_hide_complete_transfer_aba(self):
        for kind in ("keyword", "accounts", "excel", "auto"):
            with self.subTest(kind=kind):
                self._assert_effective_block_interleaving(kind, "aba")

    def _assert_effective_block_interleaving(self, kind, scenario):
        from openpyxl import load_workbook

        key = f"{scenario}-{kind}"
        app = self._make_app(key)
        app_b = self._make_app(key)
        app.block_store().add("u1", "甲", avatar="avatar-a", added_at="2026-01-01T00:00:00")
        app.pool_store().add("u2", "正常乙", added_at="2026-01-02T00:00:00")
        source_original = app.block_store().list_accounts()[0]
        if scenario == "pending":
            journal = {
                "版本": 1, "状态": "prepared", "账号": "u1", "素材目录": str(app.material_dir()),
                "源名单": "block", "源原记录": source_original, "目标原记录": None,
                "源原顺序": ["u1"], "目标原顺序": ["u2"],
            }
            workbench.atomic_write_json(app.state_dir / app._account_transfer_filename, journal)
            app.pool_store().add("u1", "甲", note="未完成副本")
            app.block_store().remove("u1")
        owner = "owner"
        job = None
        accounts_job = None
        if kind != "accounts":
            job = workbench.Search(owner, (), blocked_usernames=app.blocked_usernames)
            job.result = self._result([
                self._work("w1", "u1", "甲"), self._work("w2", "u2", "正常乙"),
            ])
            job.done.set()
            app.jobs[job.id] = job
        else:
            accounts_job = workbench.AccountSearchJob(
                owner, (), avatar_cache=app.avatars, blocked_usernames=app.blocked_usernames,
            )
            accounts_job.result = {"候选账号": [
                {"username": "u1", "昵称": "甲"}, {"username": "u2", "昵称": "正常乙"},
            ], "候选账号数": 2, "微信返回账号数": 2}
            accounts_job.done.set()
        if kind == "auto":
            job.auto_download_limit = 1
            job.auto_download_decision_deadline = time.monotonic() + 60
            job.lease = time.monotonic() + 60
            app.batch_jobs["batch"] = mock.Mock()

        store = storage.BlocklistStore(self.root / f"state-{key}")
        real_usernames = store.usernames
        real_journal_write = workbench.atomic_write_json
        captured = threading.Event()
        release = threading.Event()
        writer_done = threading.Event()
        calls = []
        result = {}
        writer_result = {}

        def paused_usernames():
            snapshot = real_usernames()
            calls.append(snapshot)
            if len(calls) == 1:
                captured.set()
                if not release.wait(5):
                    raise RuntimeError("测试等待超时")
            return snapshot

        def action():
            try:
                if kind == "keyword":
                    result["snapshot"] = job.snapshot()
                elif kind == "accounts":
                    result["snapshot"] = accounts_job.snapshot()
                elif kind == "excel":
                    result["excel"] = app.export(owner, {
                        "id": job.id, "ids": ["w1", "w2"], "sort": "forward",
                    })
                else:
                    with mock.patch.object(app, "_check_auto_download_space"), \
                            mock.patch.object(app, "ffmpeg_status", return_value={"ready": True}), \
                            mock.patch.object(app, "plan_tasks", return_value={"ticket": "ticket", "asrReady": True}) as plan, \
                            mock.patch.object(app, "start_tasks", return_value={"batchId": "batch", "radarFolder": "folder"}):
                        app._start_auto_download(owner, job, {
                            "ids": ["w2"], "count": 1, "makeScript": False,
                        })
                    result["plan"] = plan
            except Exception as err:
                result["error"] = err

        def fail_commit(path, data):
            if isinstance(data, dict) and data.get("状态") == "committed":
                raise OSError("模拟完成标记失败")
            return real_journal_write(path, data)

        def writer():
            try:
                if scenario == "pending":
                    app_b.list_blocklist()
                else:
                    with mock.patch.object(workbench, "atomic_write_json", side_effect=fail_commit):
                        try:
                            app_b.add_pool_blogger({"username": "u1", "nickname": "甲", "note": ""})
                        except workbench.RequestError as err:
                            writer_result["error"] = err
            except Exception as err:
                writer_result["fatal"] = err
            finally:
                writer_done.set()

        with mock.patch.object(app, "block_store", return_value=store), \
                mock.patch.object(store, "usernames", side_effect=paused_usernames):
            thread = threading.Thread(target=action)
            thread.start()
            self.assertTrue(captured.wait(5))
            writer_thread = threading.Thread(target=writer)
            writer_thread.start()
            time.sleep(0.1)
            writer_finished_while_read = writer_done.is_set()
            # 正确实现可让 B 等锁；先放行 A，绝不让两个线程互等。
            release.set()
            thread.join(5)
            writer_thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(writer_thread.is_alive())
        self.assertFalse(writer_finished_while_read)
        self.assertNotIn("fatal", writer_result)
        if scenario == "aba":
            self.assertIsInstance(writer_result.get("error"), workbench.RequestError)
            self.assertEqual(writer_result["error"].status, 409)
            self.assertFalse((app.state_dir / app._account_transfer_filename).exists())
        self.assertIn("u1", app.blocked_usernames())
        if kind == "keyword":
            self.assertNotIn("error", result)
            self.assertEqual([row["id"] for row in result["snapshot"]["rows"]], ["w2"])
        elif kind == "accounts":
            self.assertNotIn("error", result)
            self.assertEqual([item["username"] for item in result["snapshot"]["accounts"]], ["u2"])
        elif kind == "excel":
            self.assertIsInstance(result.get("error"), workbench.RequestError)
            self.assertEqual(result["error"].status, 400)
            exported = app.export(owner, {"id": job.id, "ids": ["w2"], "sort": "forward"})
            book = load_workbook(io.BytesIO(exported), read_only=True)
            for sheet_name in ("按转发量", "按发布日期"):
                rows = list(book[sheet_name].values)
                self.assertEqual([row[12] for row in rows[1:]], ["w2"])
            book.close()
        else:
            self.assertNotIn("error", result)
            self.assertEqual(result["plan"].call_args.args[1]["ids"], ["w2"])

    def test_r5_os_handle_lock_avoids_reaper_races_and_preserves_public_locks(self):
        public_lock = self.root / "ordinary-public.lock"
        with workbench.manifest.file_lock(public_lock):
            self.assertTrue(public_lock.is_file())
        self.assertFalse(public_lock.exists())
        stable_lock = self.root / "stable-account.lock"
        with workbench.account_lock.lock(stable_lock):
            self.assertTrue(stable_lock.is_file())
            self.assertTrue(workbench.account_lock.guard_path(stable_lock).is_file())
        self.assertFalse(stable_lock.exists())
        self.assertTrue(workbench.account_lock.guard_path(stable_lock).exists())

        script = r'''
import os, sys, time
from pathlib import Path
helper = Path(sys.argv[1])
sys.path[:0] = [str(helper), str(helper.parent / "common")]
import account_lock
from wxc import manifest
path = Path(sys.argv[2])
mode = sys.argv[3]
ready = Path(sys.argv[4])
seconds = float(sys.argv[5])
if mode == "legacy_hold":
    with manifest.file_lock(path):
        ready.write_text("entered", encoding="utf-8")
        time.sleep(seconds)
elif mode == "open_exit":
    handle = open(account_lock.guard_path(path), "a+b")
    os._exit(9)
elif mode == "lock_exit":
    with account_lock.lock(path):
        os._exit(9)
else:
    with account_lock.lock(path):
        ready.write_text("entered", encoding="utf-8")
        time.sleep(seconds)
'''

        def spawn(path, mode, ready, seconds=0):
            return subprocess.Popen([
                sys.executable, "-c", script, str(HELPER), str(path), mode, str(ready), str(seconds),
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def wait_ready(path, timeout=5):
            deadline = time.monotonic() + timeout
            while not path.is_file() and time.monotonic() < deadline:
                time.sleep(0.02)
            return path.is_file()

        for mode in ("open_exit", "lock_exit"):
            with self.subTest(exit_mode=mode):
                path = self.root / f"{mode}.lock"
                ready = self.root / f"{mode}-ready"
                proc = spawn(path, mode, ready)
                try:
                    self.assertEqual(proc.wait(timeout=5), 9)
                    started = time.monotonic()
                    with workbench.account_lock.lock(path, timeout=1):
                        pass
                    self.assertLess(time.monotonic() - started, 1)
                    self.assertFalse(path.exists())
                    self.assertTrue(workbench.account_lock.guard_path(path).exists())
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()

        old_live_lock = self.root / "old-but-live.lock"
        old_live_ready = self.root / "old-but-live-ready"
        proc = spawn(old_live_lock, "legacy_hold", old_live_ready, 0.8)
        try:
            self.assertTrue(wait_ready(old_live_ready))
            old = time.time() - 301
            os.utime(old_live_lock, (old, old))
            with self.assertRaises(workbench.UserError):
                with workbench.account_lock.lock(old_live_lock, timeout=0.2):
                    pass
            self.assertEqual(proc.wait(timeout=5), 0)
            with workbench.account_lock.lock(old_live_lock, timeout=1):
                pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

        contested = self.root / "contested-stale.lock"
        contested.write_text("999999", encoding="utf-8")
        old = time.time() - 301
        os.utime(contested, (old, old))
        ready_a = self.root / "contested-a-ready"
        ready_b = self.root / "contested-b-ready"
        proc_a = spawn(contested, "hold", ready_a, 0.8)
        proc_b = None
        try:
            self.assertTrue(wait_ready(ready_a))
            proc_b = spawn(contested, "hold", ready_b, 0.1)
            time.sleep(0.2)
            self.assertFalse(ready_b.exists())
            self.assertIsNone(proc_b.poll())
            self.assertEqual(proc_a.wait(timeout=5), 0)
            self.assertTrue(wait_ready(ready_b))
            self.assertEqual(proc_b.wait(timeout=5), 0)
            self.assertFalse(contested.exists())
            self.assertTrue(workbench.account_lock.guard_path(contested).exists())
        finally:
            for process in (proc_a, proc_b):
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait()

    def test_r6_legacy_rollback_and_bidirectional_mixed_writes(self):
        from urllib.parse import parse_qs, urlsplit

        updater = workbench.updater
        old_tree = self.root / "main-614d77b"
        fixture_archive = Path(__file__).resolve().parent / "fixtures" / "legacy-614d77b.tar.gz"
        old_tree.mkdir()
        with tarfile.open(fixture_archive, mode="r:gz") as source:
            source.extractall(old_tree)
        package = self.root / "rollback-package"
        package.mkdir()
        for name in ("维护用", "工作台原型"):
            shutil.copytree(old_tree / name, package / name)
        shutil.copy2(old_tree / "更新说明.md", package / "更新说明.md")

        def make_files(root):
            return {
                path.relative_to(root).as_posix(): path.read_bytes()
                for path in root.rglob("*") if path.is_file()
            }

        def make_manifest(files, version):
            return {
                "format": 1, "package_version": version, "platform": "mac-x86_64",
                "files": [{
                    "path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "version": "test", "mode": 0o644, "type": "file", "requires_full_package": False,
                } for path, data in sorted(files.items())],
            }

        old_files = make_files(package)
        (package / updater.MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
        (package / updater.MANIFEST_PATH).write_bytes(updater.manifest_bytes(make_manifest(old_files, "C3-OLD")))
        remote_files = dict(old_files)
        for name in ("storage.py", "workbench.py", "account_lock.py"):
            remote_files[f"维护用/源码/helper/{name}"] = (HELPER / name).read_bytes()

        def fetch(url, destination, _size, *, cancel=None, on_chunk=None):
            del cancel
            rel = parse_qs(urlsplit(url).query)["path"][0]
            Path(destination).write_bytes(remote_files[rel])
            if on_chunk:
                on_chunk(len(remote_files[rel]))

        remote = make_manifest(remote_files, "C3-NEW")
        updater.prepare_update(package, remote, COMPANY, file_fetcher=fetch)
        updater.apply_pending(package)
        shared = self.root / "rollback-material"
        app = self._make_app("rollback-current")
        app.set_material_dir(str(shared))
        app.add_pool_blogger({"username": "new-kept", "nickname": "新版保留", "note": "新版备注"})
        pool_lock = shared / ".工作台" / (storage.POOL_FILE + ".lock")
        self.assertFalse(pool_lock.exists())
        self.assertTrue(workbench.account_lock.guard_path(pool_lock).exists())
        restored = updater.restore_latest_backup(package)
        self.assertTrue(restored["recovered"])
        self.assertEqual(
            (package / "维护用/源码/helper/storage.py").read_bytes(),
            (old_tree / "维护用/源码/helper/storage.py").read_bytes(),
        )
        self.assertFalse((package / "维护用/源码/helper/account_lock.py").exists())

        old_script = r'''
import json, sys, time
from pathlib import Path
package = Path(sys.argv[1])
sys.path[:0] = [str(package / "维护用/源码/helper"), str(package / "维护用/源码/common")]
import storage
import workbench
state = Path(sys.argv[2])
material = Path(sys.argv[3])
mode = sys.argv[4]
ready = Path(sys.argv[5])
release = Path(sys.argv[6])
username = sys.argv[7]
real_lock = storage.wxc_manifest.file_lock
def short_lock(path, *args, **kwargs):
    kwargs.setdefault("timeout", 2)
    return real_lock(path, *args, **kwargs)
storage.wxc_manifest.file_lock = short_lock
if mode == "crud":
    app = workbench.Workbench(
        state, confirm=lambda *args, **kwargs: True,
        default_material_root=material, async_version_check=False, download_pause_seconds=0,
    )
    app.add_pool_blogger({"username": username, "nickname": "旧助手乙"})
    app.update_pool_note({"username": username, "note": "旧助手新备注"})
    app.add_pool_blogger({"username": "temporary", "nickname": "临时账号"})
    app.remove_pool_blogger({"username": "temporary"})
    print(json.dumps({"bloggers": app.list_pool()["bloggers"]}, ensure_ascii=False))
else:
    store = storage.PoolStore(material)
    if mode == "pause":
        real_write = storage.atomic_write_json
        def paused_write(path, data):
            if Path(path) == store.file_path:
                ready.write_text("read-and-locked", encoding="utf-8")
                deadline = time.monotonic() + 8
                while not release.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                if not release.exists():
                    raise RuntimeError("旧版测试停点等待超时")
            return real_write(path, data)
        storage.atomic_write_json = paused_write
    store.add(username, username, note="旧备注")
    print(json.dumps({"ok": True}, ensure_ascii=False))
'''
        crud = subprocess.run([
            sys.executable, "-c", old_script, str(package), str(self.root / "old-crud-state"), str(shared),
            "crud", str(self.root / "unused-ready"), str(self.root / "unused-release"), "old-added",
        ], text=True, capture_output=True, timeout=10)
        self.assertEqual(crud.returncode, 0, crud.stderr + crud.stdout)
        old_bloggers = json.loads(crud.stdout.strip().splitlines()[-1])["bloggers"]
        by_user = {item["username"]: item for item in old_bloggers}
        self.assertIn("new-kept", by_user)
        self.assertEqual(by_user["old-added"]["note"], "旧助手新备注")
        self.assertNotIn("temporary", by_user)

        def wait_file(path, timeout=5):
            deadline = time.monotonic() + timeout
            while not path.is_file() and time.monotonic() < deadline:
                time.sleep(0.02)
            return path.is_file()

        # 旧版已拿锁并读完、尚未保存；新版必须等待，最终两条都保留。
        old_first = self.root / "mixed-old-first"
        ready = self.root / "old-first-ready"
        release = self.root / "old-first-release"
        old_proc = subprocess.Popen([
            sys.executable, "-c", old_script, str(package), str(self.root / "old-first-state"), str(old_first),
            "pause", str(ready), str(release), "旧版乙",
        ], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        new_result = {}
        new_done = threading.Event()
        try:
            self.assertTrue(wait_file(ready))
            app.set_material_dir(str(old_first))
            def new_write_old_first():
                try:
                    new_result["result"] = app.add_pool_blogger({"username": "新版甲", "nickname": "新版甲"})
                except Exception as err:
                    new_result["error"] = err
                finally:
                    new_done.set()
            new_thread = threading.Thread(target=new_write_old_first)
            new_thread.start()
            time.sleep(0.2)
            new_finished_early = new_done.is_set()
            release.write_text("continue", encoding="utf-8")
            new_thread.join(5)
            old_stdout, old_stderr = old_proc.communicate(timeout=5)
            self.assertFalse(new_finished_early)
            self.assertNotIn("error", new_result)
            self.assertEqual(old_proc.returncode, 0, old_stderr + old_stdout)
            self.assertEqual(
                {item["username"] for item in storage.PoolStore(old_first).list_bloggers()},
                {"新版甲", "旧版乙"},
            )
        finally:
            release.write_text("continue", encoding="utf-8")
            if old_proc.poll() is None:
                old_proc.kill()
                old_proc.communicate()

        # 反向：新版已拿双角色锁并读完，旧版也必须等待新版保存完成。
        new_first = self.root / "mixed-new-first"
        app.set_material_dir(str(new_first))
        new_ready = threading.Event()
        new_release = threading.Event()
        real_storage_write = storage.atomic_write_json
        new_pool_file = storage.PoolStore(new_first).file_path
        new_result = {}
        old_proc = None

        def paused_new_write(path, data):
            if Path(path) == new_pool_file:
                new_ready.set()
                if not new_release.wait(5):
                    raise RuntimeError("新版测试停点等待超时")
            return real_storage_write(path, data)

        def new_write_first():
            try:
                with mock.patch.object(storage, "atomic_write_json", side_effect=paused_new_write):
                    new_result["result"] = app.add_pool_blogger({"username": "新版甲", "nickname": "新版甲"})
            except Exception as err:
                new_result["error"] = err

        new_thread = threading.Thread(target=new_write_first)
        new_thread.start()
        try:
            self.assertTrue(new_ready.wait(5))
            old_proc = subprocess.Popen([
                sys.executable, "-c", old_script, str(package), str(self.root / "new-first-old-state"), str(new_first),
                "write", str(self.root / "new-first-unused-ready"), str(self.root / "new-first-unused-release"), "旧版乙",
            ], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            time.sleep(0.2)
            old_finished_early = old_proc.poll() is not None
            new_release.set()
            new_thread.join(5)
            old_stdout, old_stderr = old_proc.communicate(timeout=5)
            self.assertFalse(old_finished_early)
            self.assertNotIn("error", new_result)
            self.assertEqual(old_proc.returncode, 0, old_stderr + old_stdout)
            self.assertEqual(
                {item["username"] for item in storage.PoolStore(new_first).list_bloggers()},
                {"新版甲", "旧版乙"},
            )
        finally:
            new_release.set()
            if new_thread.is_alive():
                new_thread.join(5)
            if old_proc is not None and old_proc.poll() is None:
                old_proc.kill()
                old_proc.communicate()

        # 第 7 轮：新版目录活锁超龄，真实旧版 unlink 目录必须失败，不能抢写。
        age_dir = self.root / "pool-directory-age"
        app.set_material_dir(str(age_dir))
        app.add_pool_blogger({"username": "base", "nickname": "原始账号", "note": "原备注"})
        age_pool = storage.PoolStore(age_dir)
        age_ready = threading.Event()
        age_release = threading.Event()
        age_result = {}
        real_storage_write = storage.atomic_write_json

        def pause_old_directory(path, data):
            if Path(path) == age_pool.file_path:
                age_ready.set()
                old = time.time() - 301
                os.utime(age_pool.lock_path, (old, old))
                if not age_release.wait(5):
                    raise RuntimeError("目录锁测试等待超时")
            return real_storage_write(path, data)

        def save_with_old_directory():
            try:
                with mock.patch.object(storage, "atomic_write_json", side_effect=pause_old_directory):
                    age_result["result"] = app.add_pool_blogger({"username": "新版甲", "nickname": "新版甲", "note": "甲备注"})
            except Exception as err:
                age_result["error"] = err

        age_thread = threading.Thread(target=save_with_old_directory)
        age_thread.start()
        old_proc = None
        try:
            self.assertTrue(age_ready.wait(5))
            old_proc = subprocess.Popen([
                sys.executable, "-c", old_script, str(package), str(self.root / "directory-age-old-state"), str(age_dir),
                "write", str(self.root / "age-unused-ready"), str(self.root / "age-unused-release"), "旧版乙",
            ], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            old_stdout, old_stderr = old_proc.communicate(timeout=5)
            self.assertNotEqual(old_proc.returncode, 0, old_stdout)
            self.assertRegex(old_stderr, r"IsADirectoryError|PermissionError")
            self.assertTrue(age_pool.lock_path.is_dir())
            age_release.set()
            age_thread.join(5)
            self.assertNotIn("error", age_result)
            saved = {item["username"]: item for item in age_pool.list_bloggers()}
            self.assertEqual(saved["base"]["note"], "原备注")
            self.assertIn("新版甲", saved)
            self.assertNotIn("旧版乙", saved)
            # 新版正常释放后，同一旧版可重试，不影响之后的回退或混写。
            retry = subprocess.run([
                sys.executable, "-c", old_script, str(package), str(self.root / "directory-retry-state"), str(age_dir),
                "write", str(self.root / "retry-ready"), str(self.root / "retry-release"), "旧版乙",
            ], text=True, capture_output=True, timeout=5)
            self.assertEqual(retry.returncode, 0, retry.stderr + retry.stdout)
            self.assertIn("旧版乙", [item["username"] for item in age_pool.list_bloggers()])
        finally:
            age_release.set()
            if age_thread.is_alive():
                age_thread.join(5)
            if old_proc is not None and old_proc.poll() is None:
                old_proc.kill()
                old_proc.communicate()

        # 旧式空文件即使超龄也属于未知归属，新版只能明确报忙，不能回收。
        unknown_dir = self.root / "unknown-old-empty"
        app.set_material_dir(str(unknown_dir))
        unknown_lock = storage.PoolStore(unknown_dir).lock_path
        unknown_lock.parent.mkdir(parents=True, exist_ok=True)
        unknown_lock.write_text("", encoding="utf-8")
        old = time.time() - 301
        os.utime(unknown_lock, (old, old))
        real_account_lock = workbench.account_lock.lock
        unknown_result = {}

        def short_account_lock(path, *args, **kwargs):
            kwargs["timeout"] = 0.3
            return real_account_lock(path, *args, **kwargs)

        try:
            with mock.patch.object(workbench.account_lock, "lock", side_effect=short_account_lock):
                app.add_pool_blogger({"username": "不得写入", "nickname": "不得写入"})
        except Exception as err:
            unknown_result["error"] = err
        self.assertIsNotNone(unknown_result.get("error"))
        self.assertTrue(unknown_lock.is_file())
        self.assertEqual(unknown_lock.read_text(encoding="utf-8"), "")
        self.assertEqual(storage.PoolStore(unknown_dir).list_bloggers(), [])
        unknown_lock.unlink()
        app.add_pool_blogger({"username": "释放后可写", "nickname": "释放后可写"})

        # 新版目录持有者异常退出，新版重开立即接管并正常释放目录。
        crash_dir = self.root / "directory-crash"
        crash_lock = storage.PoolStore(crash_dir).lock_path
        crash_script = r'''
import os, sys
from pathlib import Path
helper = Path(sys.argv[1])
sys.path[:0] = [str(helper), str(helper.parent / "common")]
import account_lock
with account_lock.lock(Path(sys.argv[2]), legacy_directory=True):
    os._exit(9)
'''
        crash_proc = subprocess.Popen([
            sys.executable, "-c", crash_script, str(HELPER), str(crash_lock),
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(crash_proc.wait(timeout=5), 9)
        self.assertTrue(crash_lock.is_dir())
        app.set_material_dir(str(crash_dir))
        started = time.monotonic()
        app.add_pool_blogger({"username": "异常后恢复", "nickname": "异常后恢复"})
        self.assertLess(time.monotonic() - started, 2)
        self.assertFalse(crash_lock.exists())
        self.assertTrue(workbench.account_lock.guard_path(crash_lock).exists())

    def test_b4_export_materialize_auto_download_and_b7_exact_username(self):
        from openpyxl import load_workbook

        app = self._make_app()
        app.block_store().add("u_blocked", "旧昵称")
        owner = "owner"
        works = [
            self._work("w_blocked", "u_blocked", "同名账号"),
            self._work("w_similar", "u_similar", "同名账号"),
            self._work("w_other", "u_other", "另一个号"),
        ]
        job = workbench.Search(owner, (), blocked_usernames=app.blocked_usernames)
        job.result = self._result(works)
        job.done.set()
        app.jobs[job.id] = job
        snap = job.snapshot()
        self.assertEqual({row["id"] for row in snap["rows"]}, {"w_similar", "w_other"})
        self.assertEqual(snap["hiddenBlockedCount"], 1)

        exported = app.export(owner, {"id": job.id, "ids": ["w_similar", "w_other"], "sort": "forward"})
        book = load_workbook(io.BytesIO(exported), read_only=True)
        for sheet_name in ("按转发量", "按发布日期"):
            rows = list(book[sheet_name].values)
            self.assertEqual({row[12] for row in rows[1:]}, {"w_similar", "w_other"})
        book.close()

        folder = app.ensure_job_materialized(owner, job.id)
        stored = json.loads((folder / radar.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(set(stored["作品"]), {"w_similar", "w_other"})

        job.auto_download_limit = 2
        job.auto_download_decision_deadline = time.monotonic() + 60
        job.lease = time.monotonic() + 60
        app.batch_jobs["batch"] = mock.Mock()
        with mock.patch.object(app, "_check_auto_download_space"), \
                mock.patch.object(app, "ffmpeg_status", return_value={"ready": True}), \
                mock.patch.object(app, "plan_tasks", return_value={"ticket": "ticket", "asrReady": True}) as plan, \
                mock.patch.object(app, "start_tasks", return_value={"batchId": "batch", "radarFolder": "folder"}):
            app._start_auto_download(owner, job, {
                "ids": ["w_similar", "w_other"], "count": 2, "makeScript": False,
            })
        self.assertEqual(plan.call_args.args[1]["ids"], ["w_similar", "w_other"])
        self.assertNotIn("w_blocked", plan.call_args.args[1]["ids"])

    def test_b4_first_page_all_blocked_still_fetches_next_page(self):
        app = self._make_app()
        app.block_store().add("u_blocked", "矩阵号")
        blocked = fake_entry("w_blocked")
        blocked["contact"]["username"] = "u_blocked"
        normal = fake_entry("w_normal")
        normal["contact"]["username"] = "u_normal"
        api = mock.Mock()
        api.search_raw.side_effect = [page([blocked], "next"), page([normal])]
        job = workbench.Search(
            "owner", (["升学"], None, None, 1, "forward"),
            blocked_usernames=app.blocked_usernames,
        )
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            job.result = job._run_search(api)
        job.done.set()
        self.assertEqual(api.search_raw.call_count, 2)
        self.assertEqual(list(job.result["作品"]), ["w_normal"])
        self.assertEqual(job.result["屏蔽作品数"], 1)
        self.assertEqual(job.result["停止原因"], "limit")
        self.assertEqual(job.result["提醒"], "已找到 1 条，达到设定条数")
        snap = job.snapshot()
        self.assertEqual([row["id"] for row in snap["rows"]], ["w_normal"])
        self.assertEqual(snap["hiddenBlockedCount"], 1)

        default_api = mock.Mock()
        default_api.search_raw.side_effect = [page([blocked], "next"), page([normal])]
        with mock.patch.object(radar, "probe", return_value={"可用": True}):
            default_result = radar.search_videos(
                ["升学"], None, None, None, api=default_api,
                checkpoint=mock.Mock(), max_results=1,
            )
        self.assertEqual(default_api.search_raw.call_count, 1)
        self.assertNotIn("屏蔽作品数", default_result)

    def test_b4_duplicate_work_missing_username_is_removed_in_either_order(self):
        from openpyxl import load_workbook

        for blocked_first in (False, True):
            with self.subTest(blocked_first=blocked_first):
                app = self._make_app()
                app.block_store().add("u_blocked", "矩阵号")
                blocked = fake_entry("dup")
                blocked["contact"]["username"] = "u_blocked"
                blocked["objectDesc"]["description"] = "升学报名"
                missing = fake_entry("dup")
                missing["contact"]["username"] = ""
                missing["objectDesc"]["description"] = "升学报名"
                first, second = (blocked, missing) if blocked_first else (missing, blocked)
                normal = fake_entry("normal")
                normal["contact"]["username"] = "u_normal"
                normal["objectDesc"]["description"] = "升学报名"
                api = mock.Mock()
                api.search_raw.side_effect = [page([first]), page([second], "next"), page([normal])]
                job = workbench.Search(
                    "owner", (["升学", "报名"], None, None, 1, "forward"),
                    blocked_usernames=app.blocked_usernames,
                )
                with mock.patch.object(radar, "probe", return_value={"可用": True}):
                    job.result = job._run_search(api)
                job.done.set()
                app.jobs[job.id] = job
                self.assertEqual(api.search_raw.call_count, 3)
                self.assertEqual(list(job.result["作品"]), ["normal"])
                self.assertEqual(job.result["屏蔽作品数"], 1)
                snap = job.snapshot()
                self.assertEqual([row["id"] for row in snap["rows"]], ["normal"])
                self.assertEqual(snap["hiddenBlockedCount"], 1)

                exported = app.export("owner", {"id": job.id, "ids": ["normal"], "sort": "forward"})
                book = load_workbook(io.BytesIO(exported), read_only=True)
                for sheet_name in ("按转发量", "按发布日期"):
                    rows = list(book[sheet_name].values)
                    self.assertEqual([row[12] for row in rows[1:]], ["normal"])
                book.close()

                job.auto_download_limit = 1
                job.auto_download_decision_deadline = time.monotonic() + 60
                job.lease = time.monotonic() + 60
                app.batch_jobs["batch"] = mock.Mock()
                with mock.patch.object(app, "_check_auto_download_space"), \
                        mock.patch.object(app, "ffmpeg_status", return_value={"ready": True}), \
                        mock.patch.object(app, "plan_tasks", return_value={"ticket": "ticket", "asrReady": True}) as plan, \
                        mock.patch.object(app, "start_tasks", return_value={"batchId": "batch", "radarFolder": "folder"}):
                    app._start_auto_download("owner", job, {"ids": ["normal"], "count": 1, "makeScript": False})
                self.assertEqual(plan.call_args.args[1]["ids"], ["normal"])

    def test_b1_b4_b8_material_dir_switch_keeps_fixed_blocklist(self):
        for has_other_list in (False, True):
            with self.subTest(has_other_list=has_other_list):
                app = self._make_app()
                app.block_store().add("u1", "矩阵号")
                first = self.root / f"first-{has_other_list}"
                target = self.root / f"target-{has_other_list}"
                app.set_material_dir(str(first))
                job = workbench.Search(
                    "owner", (), blocked_usernames=app.blocked_usernames,
                )
                job.result = self._result([
                    self._work("w1", "u1", "矩阵号"), self._work("w2", "u2", "正常号"),
                ])
                job.done.set()
                job.auto_download_limit = 1
                job.auto_download_decision_deadline = time.monotonic() + 60
                job.lease = time.monotonic() + 60
                app.jobs[job.id] = job
                if has_other_list:
                    meta = target / ".工作台"
                    meta.mkdir(parents=True)
                    (meta / "屏蔽名单.json").write_text(json.dumps({"账号": {
                        "u2": {"username": "u2", "昵称": "不该被读取的名单"},
                    }}), encoding="utf-8")
                app.set_material_dir(str(target))
                self.assertEqual(app.blocked_usernames(), {"u1"})
                self.assertEqual(len(app.list_blocklist()["blockedAccounts"]), 1)
                self.assertEqual([row["id"] for row in job.snapshot()["rows"]], ["w2"])

                app.batch_jobs["batch"] = mock.Mock()
                with mock.patch.object(app, "_check_auto_download_space"), \
                        mock.patch.object(app, "ffmpeg_status", return_value={"ready": True}), \
                        mock.patch.object(app, "plan_tasks", return_value={"ticket": "ticket", "asrReady": True}) as plan, \
                        mock.patch.object(app, "start_tasks", return_value={"batchId": "batch", "radarFolder": "folder"}):
                    app._start_auto_download("owner", job, {"ids": ["w2"], "count": 1, "makeScript": False})
                self.assertEqual(plan.call_args.args[1]["ids"], ["w2"])

    def test_s3_s6_write_failures_never_leave_accounts_in_both_lists(self):
        for error in (workbench.UserError("模拟写入失败"), OSError("模拟磁盘写入失败")):
            with self.subTest(action="block", error=error):
                app = self._make_app(f"block-{type(error).__name__}")
                store = app.pool_store()
                store.add("u1", "矩阵号", note="保留备注")
                with mock.patch.object(app, "pool_store", return_value=store), \
                        mock.patch.object(store, "remove", side_effect=error):
                    with self.assertRaises(workbench.RequestError) as caught:
                        app.add_blocked_account({"username": "u1", "nickname": "矩阵号"})
                self.assertEqual(caught.exception.status, 409)
                self.assertEqual(app.blocked_usernames(), set())
                self.assertEqual([item["username"] for item in store.list_bloggers()], ["u1"])

            with self.subTest(action="move", error=error):
                app = self._make_app(f"move-{type(error).__name__}")
                app.block_store().add("u1", "矩阵号")
                store = app.pool_store()
                with mock.patch.object(app, "pool_store", return_value=store), \
                        mock.patch.object(store, "add", side_effect=error):
                    with self.assertRaises(workbench.RequestError):
                        app.add_pool_blogger({"username": "u1", "nickname": "矩阵号", "note": ""})
                self.assertEqual(app.blocked_usernames(), {"u1"})
                self.assertEqual(store.list_bloggers(), [])

    def test_b8_current_snapshots_and_pool_snapshot_stay_available(self):
        app = self._make_app()
        owner = "owner"
        works = [self._work("w1", "u1", "改名后的矩阵号"), self._work("w2", "u2", "别的号")]
        job = workbench.Search(owner, (), blocked_usernames=app.blocked_usernames)
        job.result = self._result(works)
        job.done.set()
        app.jobs[job.id] = job
        accounts = workbench.AccountSearchJob(
            owner, (), avatar_cache=app.avatars, blocked_usernames=app.blocked_usernames,
        )
        accounts.result = {"候选账号": [
            {"username": "u1", "昵称": "改名后的矩阵号"}, {"username": "u2", "昵称": "别的号"},
        ], "候选账号数": 2, "微信返回账号数": 2}
        accounts.done.set()
        self.assertEqual(len(job.snapshot()["rows"]), 2)
        self.assertEqual(len(accounts.snapshot()["accounts"]), 2)

        app.add_blocked_account({"username": "u1", "nickname": "改名后的矩阵号"})
        self.assertEqual([row["id"] for row in job.snapshot()["rows"]], ["w2"])
        self.assertEqual(job.snapshot()["hiddenBlockedCount"], 1)
        self.assertEqual([item["username"] for item in accounts.snapshot()["accounts"]], ["u2"])
        self.assertEqual(accounts.snapshot()["hiddenBlockedCount"], 1)

        pool_job = workbench.PoolRefreshJob(owner, ())
        pool_job.result = self._result(works)
        pool_job.done.set()
        self.assertEqual({row["id"] for row in pool_job.snapshot()["rows"]}, {"w1", "w2"})
        self.assertEqual(pool_job.snapshot()["hiddenBlockedCount"], 0)

        app.remove_blocked_account({"username": "u1"})
        self.assertEqual(len(job.snapshot()["rows"]), 2)
        self.assertEqual(job.snapshot()["hiddenBlockedCount"], 0)
        self.assertEqual(len(accounts.snapshot()["accounts"]), 2)

    def test_s1_s2_s5_s6_s8_frontend_uses_existing_modules(self):
        from settings import PAGE_FILE, ROOT

        html = (ROOT / "工作台原型" / PAGE_FILE).read_text(encoding="utf-8")
        for text in (
            'data-pool-side="blocklist"', 'id="blocklist-count"', "blocklistCardHtml",
            "data-block-username", "quick-block-btn", "条屏蔽账号的视频",
            "data-block-move-pool", "移入博主池", "moveBlockedAccountToPool",
            'id="current-version-btn"', 'id="update-release-notes"', 'id="block-confirm-modal"',
            "屏蔽后搜不到这个号的视频。", "会同时从博主池移出。",
        ):
            self.assertIn(text, html)
        self.assertIn(".v-row-quick-actions", html)
        self.assertIn('class="blogger-card" data-blocked-user=', html)
        for text in (
            "block-pool-modal", "block-only-btn", "block-and-remove-pool-btn",
            "needsPoolDecision", "removeFromPool", "poolRemoveError", "只屏蔽", "一起移出",
        ):
            self.assertNotIn(text, html)
        account_card = html[html.index("  function accountCardHtml("):html.index("  function updateAccountCard(")]
        self.assertIn("data-block-username", account_card)
        self.assertIn("已屏蔽", account_card)
        self.assertIn("已屏蔽，去屏蔽名单解除", account_card)
        self.assertIn("data-live-view-blogger", account_card)
        pool_branch = account_card.split('data-live-pool-note', 1)[1]
        self.assertNotIn("data-block-username", pool_branch)
        self.assertIn("#blogger-search-list .blogger-actions { display: grid; grid-template-columns: repeat(3, 100px);", html)
        hide_fn = html[html.index("  function hideCurrentResultsFor("):html.index("  function requestBlockAccount(")]
        self.assertNotIn("liveAccountSearch.accounts =", hide_fn)
        keyword_content = html[html.index("  function keywordContent("):html.index("  function fitVideoTags(")]
        self.assertNotIn("data-block-username", keyword_content)
        metrics_content = html[html.index("  function videoMetricsHtml("):html.index("  function updateVideoRow(")]
        self.assertIn("data-block-username", metrics_content)
        self.assertIn("quick-block-btn", metrics_content)
        modal = html[html.index('<div class="modal-backdrop" id="block-confirm-modal"'):html.index("<!-- Consent & Search Progress Modal -->")]
        self.assertEqual(re.findall(r"<button[^>]*>(.*?)</button>", modal, re.S), ["取消", "确认屏蔽"])
        for route in ("/api/blocklist", "/api/blocklist/add", "/api/blocklist/remove", "/api/pool/add"):
            self.assertIn(route, server.API_METHODS)

    def test_p1_p6_search_card_refresh_allows_single_blocked_account(self):
        app = self._make_app()
        app.add_blocked_account({"username": "u1", "nickname": "甲"})
        with mock.patch.object(app, "_run_search_job", side_effect=lambda job, auto: job.done.set()):
            offer = app.offer_pool_refresh("owner", {
                "source": "search_card", "usernames": ["u1"], "names": {"u1": "甲"},
                "days": 30, "autoDownload": True,
            })
            self.assertEqual(offer["usernames"], ["u1"])
            self.assertNotIn("autoDownload", offer)
            started = app.start_pool_refresh("owner", {"ticket": offer["ticket"], "agreed": True})
            job = app.jobs[started["id"]]
            self.assertTrue(job.done.wait(5))
            self.assertEqual(job.parameters[0], ["u1"])
            self.assertEqual(job.auto_download_limit, 0)
            self.assertFalse(job.auto_download_pending)
            with self.assertRaises(workbench.RequestError):
                app.offer_pool_refresh("owner", {
                    "source": "search_card", "usernames": ["u1", "u2"],
                    "names": {"u1": "甲", "u2": "乙"}, "days": 30,
                })

        # 拉取后被屏蔽（或灰卡片查看）的作品，仍能看作品列表，但导出与顺便下载必须排除屏蔽账号。
        owner = "owner"
        mixed_job = workbench.PoolRefreshJob(owner, (["u1", "u2"], None, None, False, "forward", {"u1": "甲", "u2": "乙"}, 10))
        mixed_job.result = self._result([
            self._work("w1", "u1", "甲"),
            self._work("w2", "u2", "正常乙"),
        ])
        mixed_job.done.set()
        mixed_job.auto_download_limit = 1
        mixed_job.auto_download_decision_deadline = time.monotonic() + 120
        app.jobs[mixed_job.id] = mixed_job

        with self.assertRaises(workbench.RequestError) as export_err:
            app.export(owner, {"id": mixed_job.id, "ids": ["w1"], "sort": "forward"})
        self.assertIn("已屏蔽账号", str(export_err.exception))

        exported = app.export(owner, {"id": mixed_job.id, "ids": ["w2"], "sort": "forward"})
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(exported), read_only=True)
        self.assertEqual([row[12] for row in list(book["按转发量"].values)[1:]], ["w2"])
        book.close()

        captured_plan_ids = []
        with mock.patch.object(app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(app, "_check_auto_download_space"), \
                mock.patch.object(app, "plan_tasks", side_effect=lambda o, b: (
                    captured_plan_ids.append(list(b["ids"])) or {"ticket": "tk1", "asrReady": True}
                )), \
                mock.patch.object(app, "start_tasks", return_value={"batchId": "b1", "radarFolder": "f1"}):
            app.batch_jobs["b1"] = SimpleNamespace(done=threading.Event(), items={})
            app.decide_auto_download(owner, {
                "id": mixed_job.id, "download": True, "count": 1, "ids": ["w1", "w2"], "makeScript": False,
            })
        self.assertEqual(captured_plan_ids, [["w2"]])

        only_blocked_job = workbench.PoolRefreshJob(owner, (["u1"], None, None, False, "forward", {"u1": "甲"}, 10))
        only_blocked_job.result = self._result([self._work("w_blk", "u1", "甲")])
        only_blocked_job.done.set()
        only_blocked_job.auto_download_limit = 1
        only_blocked_job.auto_download_decision_deadline = time.monotonic() + 120
        app.jobs[only_blocked_job.id] = only_blocked_job
        with mock.patch.object(app, "plan_tasks") as plan_mock:
            with self.assertRaises(workbench.RequestError) as auto_err:
                app.decide_auto_download(owner, {
                    "id": only_blocked_job.id, "download": True, "count": 1, "ids": ["w_blk"], "makeScript": False,
                })
        self.assertIn("已屏蔽账号", str(auto_err.exception))
        plan_mock.assert_not_called()

        # 两页并发交错重放：A 页确认顺便下载 1 条（甲在前），在筛出甲之后、进入真实任务计划/入队之前，
        # B 页真实完成屏蔽甲；继续 A 后，真实入队队列只能接收乙，绝不能把甲放进队列。
        app_race = self._make_app("race")
        race_job = workbench.PoolRefreshJob(owner, (["u1", "u2"], None, None, False, "forward", {"u1": "甲", "u2": "乙"}, 10))
        race_job.result = self._result([
            self._work("w_r1", "u1", "甲"),
            self._work("w_r2", "u2", "正常乙"),
        ])
        race_job.done.set()
        race_job.auto_download_limit = 1
        race_job.auto_download_decision_deadline = time.monotonic() + 120
        app_race.jobs[race_job.id] = race_job

        real_plan_tasks = app_race.plan_tasks
        race_injected = {"done": False}

        def plan_with_interleaved_block(req_owner, req_body):
            if not race_injected["done"]:
                race_injected["done"] = True
                app_race.add_blocked_account({"username": "u1", "nickname": "甲"})
            return real_plan_tasks(req_owner, req_body)

        with mock.patch.object(app_race, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(app_race, "_check_auto_download_space"), \
                mock.patch.object(app_race, "plan_tasks", side_effect=plan_with_interleaved_block), \
                mock.patch.object(tasks.BatchTaskJob, "run", lambda self: self.done.set()):
            started_race = app_race.decide_auto_download(owner, {
                "id": race_job.id, "download": True, "count": 1, "ids": ["w_r1", "w_r2"], "makeScript": False,
            })
        self.assertEqual([item["workId"] for item in started_race["tasks"]], ["w_r2"])
        race_batch = app_race.batch_jobs[started_race["batchId"]]
        self.assertEqual(list(race_batch.items.keys()), ["w_r2"])
        self.assertEqual(race_job.auto_download_decision, "yes")

        # 若入队前甲、乙全被屏蔽，A 页返回 409、队列不新增任务、状态按 no 收尾。
        app_race_all = self._make_app("race-all")
        race_all_job = workbench.PoolRefreshJob(owner, (["u2"], None, None, False, "forward", {"u2": "正常乙"}, 10))
        race_all_job.result = self._result([self._work("w_r3", "u2", "正常乙")])
        race_all_job.done.set()
        race_all_job.auto_download_limit = 1
        race_all_job.auto_download_decision_deadline = time.monotonic() + 120
        app_race_all.jobs[race_all_job.id] = race_all_job

        real_start_tasks = app_race_all.start_tasks
        batches_before_all_block = len(app_race_all.batch_jobs)

        def start_after_all_blocked(req_owner, req_body, **kwargs):
            app_race_all.add_blocked_account({"username": "u2", "nickname": "正常乙"})
            return real_start_tasks(req_owner, req_body, **kwargs)

        with mock.patch.object(app_race_all, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(app_race_all, "_check_auto_download_space"), \
                mock.patch.object(app_race_all, "start_tasks", side_effect=start_after_all_blocked):
            with self.assertRaises(workbench.RequestError) as race_err:
                app_race_all.decide_auto_download(owner, {
                    "id": race_all_job.id, "download": True, "count": 1, "ids": ["w_r3"], "makeScript": False,
                })
        self.assertEqual(race_err.exception.status, 409)
        self.assertIn("已屏蔽账号", str(race_err.exception))
        self.assertEqual(len(app_race_all.batch_jobs), batches_before_all_block)
        self.assertEqual(race_all_job.auto_download_decision, "no")

        # 解除屏蔽使最终入队条数从 1 条增至 2 条时，必须按最终条数重新检查空间：
        # 26 MB 时初检 1 条（25 MB）通过，复核 2 条（50 MB）应拒绝入队；60 MB 时允许 2 条入队。
        for free_mb, expect_ok in ((26, False), (60, True)):
            with self.subTest(free_mb=free_mb, expect_ok=expect_ok):
                app_space = self._make_app(f"space-{free_mb}")
                app_space.add_blocked_account({"username": "u1", "nickname": "甲"})
                space_job = workbench.PoolRefreshJob(
                    owner, (["u1", "u2"], None, None, False, "forward", {"u1": "甲", "u2": "乙"}, 10),
                )
                space_job.result = self._result([
                    self._work("w_s1", "u1", "甲"),
                    self._work("w_s2", "u2", "正常乙"),
                ])
                space_job.done.set()
                space_job.auto_download_limit = 2
                space_job.auto_download_decision_deadline = time.monotonic() + 120
                app_space.jobs[space_job.id] = space_job

                real_start = app_space.start_tasks
                batches_before = len(app_space.batch_jobs)

                def start_after_unblock(req_owner, req_body, **kwargs):
                    app_space.remove_blocked_account({"username": "u1"})
                    return real_start(req_owner, req_body, **kwargs)

                with mock.patch.object(app_space, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                        mock.patch.object(
                            app_space, "material_space",
                            return_value={"materialDir": str(app_space.material_dir()), "freeBytes": free_mb * 1024 * 1024, "ready": True, "missing": []},
                        ), \
                        mock.patch.object(app_space, "start_tasks", side_effect=start_after_unblock), \
                        mock.patch.object(tasks.BatchTaskJob, "run", lambda self: self.done.set()):
                    if expect_ok:
                        started_space = app_space.decide_auto_download(owner, {
                            "id": space_job.id, "download": True, "count": 2, "ids": ["w_s1", "w_s2"], "makeScript": False,
                        })
                        self.assertEqual([item["workId"] for item in started_space["tasks"]], ["w_s1", "w_s2"])
                        self.assertEqual(list(app_space.batch_jobs[started_space["batchId"]].items.keys()), ["w_s1", "w_s2"])
                    else:
                        with self.assertRaises(workbench.RequestError) as space_err:
                            app_space.decide_auto_download(owner, {
                                "id": space_job.id, "download": True, "count": 2, "ids": ["w_s1", "w_s2"], "makeScript": False,
                            })
                        self.assertEqual(space_err.exception.status, 409)
                        self.assertIn("硬盘空间不够", str(space_err.exception))
                        self.assertEqual(len(app_space.batch_jobs), batches_before)

        # 另一页在入队前解除屏蔽并切换全局保存位置时，空间复核必须检查本批任务实际写入的原目录：
        # 原盘 26 MB / 新盘 60 MB -> 拒绝入队；原盘 60 MB / 新盘 26 MB -> 允许入队且仍写入原盘。
        for old_mb, new_mb, expect_ok in ((26, 60, False), (60, 26, True)):
            with self.subTest(old_mb=old_mb, new_mb=new_mb, expect_ok=expect_ok):
                app_switch = self._make_app(f"switch-{old_mb}-{new_mb}")
                disk_a = self.root / f"disk-a-{old_mb}"
                disk_b = self.root / f"disk-b-{new_mb}"
                disk_a.mkdir(parents=True, exist_ok=True)
                disk_b.mkdir(parents=True, exist_ok=True)
                app_switch.set_material_dir(str(disk_a))
                app_switch.add_blocked_account({"username": "u1", "nickname": "甲"})

                switch_job = workbench.PoolRefreshJob(
                    owner, (["u1", "u2"], None, None, False, "forward", {"u1": "甲", "u2": "乙"}, 10),
                )
                switch_job.result = self._result([
                    self._work("w_sw1", "u1", "甲"),
                    self._work("w_sw2", "u2", "正常乙"),
                ])
                switch_job.done.set()
                switch_job.auto_download_limit = 2
                switch_job.auto_download_decision_deadline = time.monotonic() + 120
                app_switch.jobs[switch_job.id] = switch_job

                real_prepare = app_switch.prepare_job_context
                batches_before = len(app_switch.batch_jobs)

                def prepare_then_switch_dir(req_owner, req_job_id):
                    ctx = real_prepare(req_owner, req_job_id)
                    app_switch.remove_blocked_account({"username": "u1"})
                    app_switch.set_material_dir(str(disk_b))
                    return ctx

                def fake_disk_usage(path):
                    target = str(Path(path).resolve())
                    if target.startswith(str(disk_b.resolve())):
                        free = new_mb * 1024 * 1024
                    else:
                        free = old_mb * 1024 * 1024
                    return SimpleNamespace(total=free * 2, used=free, free=free)

                with mock.patch.object(app_switch, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                        mock.patch.object(workbench.shutil, "disk_usage", side_effect=fake_disk_usage), \
                        mock.patch.object(app_switch, "prepare_job_context", side_effect=prepare_then_switch_dir), \
                        mock.patch.object(tasks.BatchTaskJob, "run", lambda self: self.done.set()):
                    if expect_ok:
                        started_sw = app_switch.decide_auto_download(owner, {
                            "id": switch_job.id, "download": True, "count": 2, "ids": ["w_sw1", "w_sw2"], "makeScript": False,
                        })
                        self.assertEqual([item["workId"] for item in started_sw["tasks"]], ["w_sw1", "w_sw2"])
                        batch_sw = app_switch.batch_jobs[started_sw["batchId"]]
                        self.assertEqual(Path(batch_sw.material_root).resolve(), disk_a.resolve())
                    else:
                        with self.assertRaises(workbench.RequestError) as sw_err:
                            app_switch.decide_auto_download(owner, {
                                "id": switch_job.id, "download": True, "count": 2, "ids": ["w_sw1", "w_sw2"], "makeScript": False,
                            })
                        self.assertEqual(sw_err.exception.status, 409)
                        self.assertIn("硬盘空间不够", str(sw_err.exception))
                        self.assertEqual(len(app_switch.batch_jobs), batches_before)

        # _run_search_job 在拉取期间账号被屏蔽导致零有效作品时，自动按不顺便下载收尾。
        run_job = workbench.PoolRefreshJob(owner, (["u1"], None, None, False, "forward", {"u1": "甲"}, 10))
        run_job.result = self._result([self._work("w_run_blk", "u1", "甲")])
        with mock.patch.object(run_job, "run", side_effect=lambda: run_job.done.set()):
            app._run_search_job(run_job, {"count": 1})
        self.assertEqual(run_job.auto_download_limit, 0)
        self.assertEqual(run_job.auto_download_decision, "no")

    def test_p7_unexpected_error_logs_scrubbed_traceback(self):
        app = self._make_app()
        req = self._pair(app)
        log_path = self.root / "logs" / "helper.log"
        long_diag = "D" * 520 + "DIAG_TAIL_MARKER"

        def boom():
            raise PermissionError(
                '访问被拒 一次性口令：87654321\n'
                '{"一次性口令": "json_code_1122", "passcode": "json_pass_3344"}\n'
                "{'一次性口令': 'py_code_5566', 'passcode': 'py_pass_7788'}\n"
                '安全口令：\n99887766\n'
                'password:\nnext_line_secret\n'
                'sk-secret1234567890 api_key=topsecret '
                'https://example.com/path?token=abc 微信：wxid_test123 13800138000 a@b.com '
                + long_diag
            )

        with mock.patch.object(server, "helper_log_path", return_value=log_path), \
                mock.patch.object(app, "list_pool", side_effect=boom):
            status, body = req("/api/pool?token=leak123")
        self.assertEqual(status, 500)
        self.assertIn("本机助手出错（PermissionError）", body["error"])
        self.assertNotIn("Traceback", body["error"])
        content = log_path.read_text(encoding="utf-8")
        self.assertIn("GET /api/pool -> PermissionError", content)
        self.assertIn("Traceback (most recent call last):", content)
        self.assertIn("in boom", content)
        self.assertIn("DIAG_TAIL_MARKER", content)
        for secret in (
            "87654321", "json_code_1122", "json_pass_3344",
            "py_code_5566", "py_pass_7788", "99887766", "next_line_secret",
            "sk-secret1234567890", "topsecret", "leak123",
            "wxid_test123", "13800138000", "a@b.com", "https://example.com",
        ):
            self.assertNotIn(secret, content)

        with mock.patch.object(server, "helper_log_path", side_effect=PermissionError("log denied")), \
                mock.patch.object(app, "list_pool", side_effect=boom):
            status2, body2 = req("/api/pool")
        self.assertEqual(status2, 500)
        self.assertIn("本机助手出错（PermissionError）", body2["error"])


class PasteLinksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.state_dir = self.root / "state"
        self.mat_dir = self.root / "materials"

    def _make_app(self, *, api_factory=None):
        return workbench.Workbench(
            self.state_dir,
            confirm=mock.Mock(return_value=True),
            default_material_root=self.mat_dir,
            async_version_check=False,
            download_pause_seconds=0.0,
            api_factory=api_factory,
        )

    def _pair(self, app):
        listener = SimpleNamespace(app=app, host_header="127.0.0.1:8766", local_address=LOCAL)

        def request(path, token="", data=None):
            fields = {"Host": listener.host_header, "X-WXC-Workbench": "1", "Origin": LOCAL}
            if token:
                fields["Authorization"] = "Bearer " + token
            body = b"" if data is None else json.dumps(data).encode()
            if data is not None:
                fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            raw = f"{'POST' if data is not None else 'GET'} {path} HTTP/1.1\r\n" + "".join(
                f"{key}: {value}\r\n" for key, value in fields.items()
            ) + "\r\n"
            sock = MemoryConnection(raw.encode() + body)
            server.Handler(sock, ("127.0.0.1", 1234), listener)
            meta, resp = sock.output.getvalue().split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            if b"application/json" in meta and resp:
                resp = json.loads(resp)
            return status, resp

        self.assertEqual(request("/api/pair/request", data={})[0], 200)
        token = request("/api/pair", data={"code": app.pair_request["code"]})[1]["token"]
        owner = app.authenticate(LOCAL, token)
        return lambda route, data=None: request(route, token=token, data=data), owner

    @staticmethod
    def _raw_feed_obj(oid, username="u_norm", nickname="正常博主", *, with_secrets=False):
        media = {
            "videoPlayLen": 45,
            "coverUrl": "https://finder.video.qq.com/cover.jpg",
        }
        if with_secrets:
            media.update({
                "url": "https://finder.video.qq.com/SECRET_SIGNED_URL_XYZ",
                "urlToken": "SECRET_URL_TOKEN_XYZ",
                "decodeKey": "SECRET_DECODE_KEY_XYZ",
                "spec": [{"fileFormat": "xWT111", "url": "https://finder.video.qq.com/SECRET_SPEC_XYZ"}],
                "fullUrl": "https://finder.video.qq.com/SECRET_FULL_URL_XYZ",
            })
        return {
            "id": oid,
            "createtime": 1764720000,
            "objectNonceId": f"nonce_{oid}",
            "objectExtend": {"exportId": f"export_{oid}"},
            "contact": {"username": username, "nickname": nickname},
            "objectDesc": {
                "description": "升学规划分享 #广州小升初 #升学",
                "mediaType": 4,
                "shortTitle": [{"shortTitle": f"标题_{oid}"}],
                "media": [media],
            },
            "forwardCount": 321,
            "likeCount": 120,
            "favCount": 88,
            "commentCount": 19,
        }

    def _wait_done(self, req, job_id):
        for _ in range(100):
            status, snap = req("/api/links/progress", {"id": job_id})
            self.assertEqual(status, 200)
            if snap.get("done"):
                return snap
            time.sleep(0.02)
        self.fail("LinkParseJob timed out")

    def test_l2_l3_extract_sph_links_and_empty_rejects_without_downloader(self):
        text = (
            "【家长必看】https://weixin.qq.com/sph/A35uegihHN。 复制打开\n"
            "跳转重复：https://channels.weixin.qq.com/finder-preview/pages/sph?id=A35uegihHN\n"
            "长地址：https://channels.weixin.qq.com/finder-preview/pages/sph?foo=1&id=B99xyz_12）\n"
            "不认得：https://mp.weixin.qq.com/s/abc123\n"
            "不认得重复：https://mp.weixin.qq.com/s/abc123\n"
        )
        extracted = radar.extract_sph_links(text)
        self.assertFalse(extracted["truncated"])
        self.assertEqual(extracted["total_valid"], 2)
        self.assertEqual(
            [item["normalized"] for item in extracted["valid"]],
            ["https://weixin.qq.com/sph/A35uegihHN", "https://weixin.qq.com/sph/B99xyz_12"],
        )
        self.assertEqual(extracted["invalid"], [{"url": "https://mp.weixin.qq.com/s/abc123", "reason": "认不出来"}])

        many_lines = "\n".join(f"https://weixin.qq.com/sph/ID{i:03d}" for i in range(55))
        many = radar.extract_sph_links(many_lines, max_count=50)
        self.assertTrue(many["truncated"])
        self.assertEqual(many["total_valid"], 55)
        self.assertEqual(len(many["valid"]), 50)
        self.assertEqual(many["valid"][0]["normalized"], "https://weixin.qq.com/sph/ID000")
        self.assertEqual(many["valid"][-1]["normalized"], "https://weixin.qq.com/sph/ID049")

        app = self._make_app()
        req, _ = self._pair(app)
        with mock.patch.object(service, "start") as start_mock:
            for bad_text in ("", "只有一段普通文字", "https://example.com/a\nhttps://mp.weixin.qq.com/s/1"):
                status, body = req("/api/links/consent", {"text": bad_text})
                self.assertEqual(status, 400)
                self.assertEqual(body["error"], "没找到视频号链接")
        start_mock.assert_not_called()

    def test_l4_l5_l11_parse_lifecycle_success_fail_cancel(self):
        # 1. 成功 + 空 object.id 判失败 (L5) + 认不出来 + 微信断开 (L11) + 上网恢复 (L4)
        obj_ok = self._raw_feed_obj("15001", "u_ok", "陶阿狗君")

        class FakeLinksApi:
            def __init__(self):
                self.seen_urls = []

            def channels_connected(self):
                return True

            def parse_sph(self, url):
                self.seen_urls.append(url)
                if url.endswith("/A35uegihHN"):
                    return obj_ok
                if url.endswith("/BADID00001"):
                    # 模拟 code=0 但无 object.id (L5)
                    return None
                raise radar.ApiUnavailable("连不上本机下载器")

        fake_api = FakeLinksApi()
        app = self._make_app(api_factory=lambda: fake_api)
        req, _ = self._pair(app)
        text = (
            "https://channels.weixin.qq.com/finder-preview/pages/sph?id=A35uegihHN\n"
            "https://weixin.qq.com/sph/BADID00001\n"
            "https://weixin.qq.com/sph/DISCONN001\n"
            "https://example.com/not-sph\n"
        )
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop_mock, \
                mock.patch.object(service, "pid_alive", return_value=True):
            status, offer = req("/api/links/consent", {"text": text})
            self.assertEqual(status, 200)
            self.assertEqual(offer["validCount"], 3)
            self.assertEqual(offer["invalidCount"], 1)
            status, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            self.assertEqual(status, 200)
            snap = self._wait_done(req, started["id"])

        stop_mock.assert_called_once()
        self.assertEqual(fake_api.seen_urls, [
            "https://weixin.qq.com/sph/A35uegihHN",
            "https://weixin.qq.com/sph/BADID00001",
            "https://weixin.qq.com/sph/DISCONN001",
        ])
        self.assertEqual(snap["mode"], "links")
        self.assertEqual([r["id"] for r in snap["rows"]], ["15001"])
        self.assertEqual(snap["failedLinks"], [
            {"url": "https://example.com/not-sph", "reason": "认不出来"},
            {"url": "https://weixin.qq.com/sph/BADID00001", "reason": "视频已删除或链接无效"},
            {"url": "https://weixin.qq.com/sph/DISCONN001", "reason": "微信没连上"},
        ])
        self.assertIn("已结束连接并核对上网设置", snap["recovery"])

        # Api.parse_sph 面对真实返回缺少 object.id 的载荷时返回 None (L5)
        raw_api = workbench.radar.Api()
        with mock.patch.object(raw_api, "channels_connected", return_value=True), \
                mock.patch.object(raw_api, "get", return_value={"code": 0, "data": {"data": {"object": {}}}}):
            self.assertIsNone(raw_api.parse_sph("https://weixin.qq.com/sph/NOID"))

        # 2. 失败（例如下载器意外退出）与取消也调用 stop_verified 恢复上网设置 (L4)
        class WaitingApi:
            def channels_connected(self):
                return False

        app2 = self._make_app(api_factory=lambda: WaitingApi())
        req2, _ = self._pair(app2)
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop_fail_mock, \
                mock.patch.object(service, "pid_alive", side_effect=[True, False]):
            _, offer2 = req2("/api/links/consent", {"text": "https://weixin.qq.com/sph/FAIL001"})
            _, started2 = req2("/api/links/start", {"ticket": offer2["ticket"], "agreed": True})
            snap2 = self._wait_done(req2, started2["id"])
        self.assertTrue(snap2["error"])
        stop_fail_mock.assert_called_once()

        app3 = self._make_app(api_factory=lambda: WaitingApi())
        req3, _ = self._pair(app3)
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}) as stop_cancel_mock, \
                mock.patch.object(service, "pid_alive", return_value=True):
            _, offer3 = req3("/api/links/consent", {"text": "https://weixin.qq.com/sph/CANCEL001"})
            _, started3 = req3("/api/links/start", {"ticket": offer3["ticket"], "agreed": True})
            time.sleep(0.05)
            cancel_status, _ = req3("/api/links/cancel", {"id": started3["id"]})
            self.assertEqual(cancel_status, 200)
            snap3 = self._wait_done(req3, started3["id"])
        self.assertEqual(snap3["errorCode"], "cancelled")
        stop_cancel_mock.assert_called_once()

    def test_l9_l10_blocked_account_visible_exportable_and_move_to_pool(self):
        obj_blk = self._raw_feed_obj("16001", "u_blk", "自家矩阵号")
        obj_pool = self._raw_feed_obj("16002", "u_pool", "已在池博主")

        class FakeApi:
            def channels_connected(self):
                return True

            def parse_sph(self, url):
                return obj_blk if url.endswith("BLK") else obj_pool

        app = self._make_app(api_factory=lambda: FakeApi())
        req, _ = self._pair(app)
        self.assertEqual(req("/api/blocklist/add", {"username": "u_blk", "nickname": "自家矩阵号"})[0], 200)
        self.assertEqual(req("/api/pool/add", {"username": "u_pool", "nickname": "已在池博主"})[0], 200)

        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(service, "pid_alive", return_value=True):
            _, offer = req("/api/links/consent", {"text": "https://weixin.qq.com/sph/BLK\nhttps://weixin.qq.com/sph/POOL"})
            _, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            snap = self._wait_done(req, started["id"])

        self.assertEqual({row["id"] for row in snap["rows"]}, {"16001", "16002"})
        export_status, export_bytes = req("/api/export", {"id": started["id"], "ids": ["16001", "16002"], "sort": "forward"})
        self.assertEqual(export_status, 200)
        self.assertTrue(isinstance(export_bytes, bytes) and export_bytes[:2] == b"PK")

        # 移入博主池 (L9 / S6)：解除屏蔽并加入博主池
        move_status, moved = req("/api/pool/add", {"username": "u_blk", "nickname": "自家矩阵号", "note": ""})
        self.assertEqual(move_status, 200)
        self.assertTrue(moved["removedFromBlocklist"])
        self.assertEqual(moved["blockedAccounts"], [])
        self.assertIn("u_blk", {item["username"] for item in moved["bloggers"]})

    def test_l12_secrets_never_persisted_to_disk_export_or_logs(self):
        from openpyxl import load_workbook

        obj_secret = self._raw_feed_obj("17001", "u_sec", "保密测试博主", with_secrets=True)

        class SecretApi:
            def channels_connected(self):
                return True

            def parse_sph(self, url):
                return obj_secret

        app = self._make_app(api_factory=lambda: SecretApi())
        req, owner = self._pair(app)
        with mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(service, "pid_alive", return_value=True):
            _, offer = req("/api/links/consent", {"text": "https://weixin.qq.com/sph/SEC001"})
            _, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            snap = self._wait_done(req, started["id"])

        folder = app.ensure_job_materialized(owner, started["id"])
        radar_text = (folder / "雷达结果.json").read_text(encoding="utf-8")
        manifest_text = (folder / "素材清单.json").read_text(encoding="utf-8")
        snap_text = json.dumps(snap, ensure_ascii=False)

        export_status, export_bytes = req("/api/export", {"id": started["id"], "ids": ["17001"], "sort": "forward"})
        self.assertEqual(export_status, 200)
        book = load_workbook(io.BytesIO(export_bytes), read_only=True)
        excel_text = "\n".join(
            str(cell)
            for name in book.sheetnames
            for row in book[name].iter_rows(values_only=True)
            for cell in row
            if cell is not None
        )
        book.close()

        for marker in (
            "SECRET_SIGNED_URL_XYZ",
            "SECRET_URL_TOKEN_XYZ",
            "SECRET_DECODE_KEY_XYZ",
            "SECRET_SPEC_XYZ",
            "SECRET_FULL_URL_XYZ",
        ):
            self.assertNotIn(marker, snap_text)
            self.assertNotIn(marker, radar_text)
            self.assertNotIn(marker, manifest_text)
            self.assertNotIn(marker, excel_text)

    def test_l2_dedupes_and_filters_noise_before_50_cap(self):
        lines = (
            [f"普通分享文字 https://example.com/noise/{i}" for i in range(15)]
            + ["https://weixin.qq.com/sph/DUP_FIRST"] * 10
            + [f"https://weixin.qq.com/sph/UNIQ_{i:02d}" for i in range(55)]
        )
        app = self._make_app()
        req, _owner = self._pair(app)
        status, offer = req("/api/links/consent", {"text": "\n".join(lines)})
        self.assertEqual(status, 200)
        self.assertEqual(offer["validCount"], 50)
        self.assertEqual(offer["totalValid"], 56)
        self.assertTrue(offer["truncated"])
        self.assertEqual(offer["invalidCount"], 15)

    def test_l7_l12_memory_download_and_manual_retry_directly_via_parse_sph(self):
        from wxc import media

        obj_first = self._raw_feed_obj("18001", "u_mem", "内存下载博主", with_secrets=True)
        obj_retry = self._raw_feed_obj("18001", "u_mem", "内存下载博主", with_secrets=True)
        obj_retry["objectDesc"]["media"][0]["url"] = "https://finder.video.qq.com/RETRY_SIGNED_URL_999"

        class LinkDownloadApi:
            def __init__(self):
                self.parse_urls = []
                self.created_objects = []
                self.tasks = {}
                self.next_tid = 900
                self.attempt = 0
                self.profile_calls = 0

            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def parse_sph(self, url):
                self.parse_urls.append(url)
                return obj_retry if len(self.parse_urls) > 1 else obj_first

            def fetch_feed_profile(self, **_kw):
                self.profile_calls += 1
                return obj_first

            def fetch_feeds(self, *_args, **_kw):
                raise AssertionError("带原短链的手动重试不应再查博主列表")

            def list_tasks(self):
                return list(self.tasks.values())

            def create_tasks(self, objects):
                out = []
                for item in objects:
                    self.created_objects.append(item)
                    tid = self.next_tid
                    self.next_tid += 1
                    self.attempt += 1
                    if self.attempt == 1:
                        # 首次在下载器模拟失败，以便随后验证重试会重走 parse_sph 获取新地址
                        self.tasks[tid] = {"id": tid, "status": 6, "error": "模拟下载失败"}
                    else:
                        dl_dir = Path(item["download_dir"])
                        dl_dir.mkdir(parents=True, exist_ok=True)
                        mp4 = dl_dir / "18001.mp4"
                        mp4.write_bytes(b"mp4")
                        self.tasks[tid] = {
                            "id": tid, "status": 5, "progress": 100,
                            "files": [{"kind": "video", "file_path": str(mp4)}],
                        }
                    out.append({"code": 0, "data": {"id": tid}})
                return out

            def start_tasks(self, ids):
                return [{"task_id": i, "success": True} for i in ids]

        fake_api = LinkDownloadApi()
        app = self._make_app(api_factory=lambda: fake_api)
        req, _owner = self._pair(app)
        log_path = self.root / "logs" / "helper.log"
        fake_ff = self.root / "ffmpeg"
        fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_ff.chmod(0o755)

        with mock.patch.object(server, "helper_log_path", return_value=log_path), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}):
            _, offer = req("/api/links/consent", {"text": "https://channels.weixin.qq.com/finder-preview/pages/sph?id=MEM001"})
            _, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            snap = self._wait_done(req, started["id"])
            self.assertEqual(snap["rows"][0]["id"], "18001")
            self.assertEqual(len(fake_api.parse_urls), 1)

            st_plan, plan = req("/api/tasks/plan", {"jobId": started["id"], "ids": ["18001"], "mode": "video"})
            self.assertEqual(st_plan, 200)
            st_dl, dl_started = req("/api/tasks/start", {"ticket": plan["ticket"], "agreed": True})
            self.assertEqual(st_dl, 200)
            batch1 = app.batch_jobs[dl_started["batchId"]]
            self.assertTrue(batch1.done.wait(8))
            # 首次下载直接复用内存里的 parse_sph 结果，不额外重复请求 parse_sph
            self.assertEqual(len(fake_api.parse_urls), 1)
            self.assertEqual(
                fake_api.created_objects[0]["content"]["objectDesc"]["media"][0]["url"],
                "https://finder.video.qq.com/SECRET_SIGNED_URL_XYZ",
            )

            # 失败后点重试：普通详情虽能返回旧地址，也必须直接按原短链取新地址
            radar_folder = dl_started["radarFolder"]
            st_retry, retry_offer = req("/api/tasks/retry", {"workId": "18001", "radarFolder": radar_folder, "mode": "video"})
            self.assertEqual(st_retry, 200)
            st_retry2, retry_started = req("/api/tasks/retry", {
                "workId": "18001", "radarFolder": radar_folder, "mode": "video",
                "ticket": retry_offer["ticket"], "agreed": True,
            })
            self.assertEqual(st_retry2, 200)
            batch2 = app.batch_jobs[retry_started["batchId"]]
            self.assertTrue(batch2.done.wait(8))
            self.assertEqual(fake_api.profile_calls, 0)
            self.assertEqual(fake_api.parse_urls, ["https://weixin.qq.com/sph/MEM001", "https://weixin.qq.com/sph/MEM001"])
            self.assertEqual(
                fake_api.created_objects[1]["content"]["objectDesc"]["media"][0]["url"],
                "https://finder.video.qq.com/RETRY_SIGNED_URL_999",
            )

        listed = req("/api/tasks")[1]["tasks"]
        self.assertEqual(listed[0]["step"], "done")
        folder = app.material_dir() / radar_folder
        written_texts = [
            p.read_text(encoding="utf-8")
            for p in self.root.rglob("*.json")
        ] + [
            json.dumps(listed, ensure_ascii=False),
            log_path.read_text(encoding="utf-8") if log_path.is_file() else "",
        ]
        self.assertIn((folder / "雷达结果.json").read_text(encoding="utf-8"), written_texts)
        self.assertIn((folder / "素材清单.json").read_text(encoding="utf-8"), written_texts)
        for marker in (
            "SECRET_SIGNED_URL_XYZ",
            "RETRY_SIGNED_URL_999",
            "SECRET_URL_TOKEN_XYZ",
            "SECRET_DECODE_KEY_XYZ",
            "SECRET_SPEC_XYZ",
            "SECRET_FULL_URL_XYZ",
        ):
            for text in written_texts:
                self.assertNotIn(marker, text)

    def _assert_expired_memory_download_refreshes(self, failure, fresh_marker):
        from wxc import media

        obj_first = self._raw_feed_obj("18002", "u_expired", "过期地址博主", with_secrets=True)
        obj_fresh = self._raw_feed_obj("18002", "u_expired", "过期地址博主", with_secrets=True)
        obj_fresh["objectDesc"]["media"][0]["url"] = f"https://finder.video.qq.com/{fresh_marker}"

        class ExpiringDownloadApi:
            def __init__(self):
                self.parse_urls = []
                self.created_objects = []
                self.tasks = {}
                self.next_tid = 950

            def channels_connected(self):
                return True

            def require_channels(self):
                return True

            def parse_sph(self, url):
                self.parse_urls.append(url)
                return obj_first if len(self.parse_urls) == 1 else obj_fresh

            def fetch_feed_profile(self, **_kw):
                raise AssertionError("过期后应直接按原短链刷新，不应再查普通详情")

            def fetch_feeds(self, *_args, **_kw):
                raise AssertionError("过期后应直接按原短链刷新，不应再查博主列表")

            def list_tasks(self):
                return list(self.tasks.values())

            def create_tasks(self, objects):
                out = []
                for item in objects:
                    self.created_objects.append(item)
                    tid = self.next_tid
                    self.next_tid += 1
                    if len(self.created_objects) == 1:
                        self.tasks[tid] = {
                            "id": tid, "status": 6,
                            "error": failure,
                        }
                    else:
                        dl_dir = Path(item["download_dir"])
                        dl_dir.mkdir(parents=True, exist_ok=True)
                        mp4 = dl_dir / "18002.mp4"
                        mp4.write_bytes(b"mp4")
                        self.tasks[tid] = {
                            "id": tid, "status": 5, "progress": 100,
                            "files": [{"kind": "video", "file_path": str(mp4)}],
                        }
                    out.append({"code": 0, "data": {"id": tid}})
                return out

            def start_tasks(self, ids):
                return [{"task_id": i, "success": True} for i in ids]

        fake_api = ExpiringDownloadApi()
        app = self._make_app(api_factory=lambda: fake_api)
        req, _owner = self._pair(app)
        log_path = self.root / "logs" / "helper.log"

        def fake_frame(mp4, *_args, **_kw):
            frame = Path(mp4).parent / "视频画面.jpg"
            frame.write_bytes(b"jpg")
            return frame

        with mock.patch.object(server, "helper_log_path", return_value=log_path), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "pid_alive", return_value=True), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", return_value={"全部正常": True}), \
                mock.patch.object(app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(tasks, "capture_video_frame", side_effect=fake_frame), \
                mock.patch.object(tasks, "save_cover_image", return_value=None), \
                mock.patch.object(media, "verify_download", return_value={"已检查": True, "通过": True, "宽高": "720x1280", "时长秒": 60}):
            _, offer = req("/api/links/consent", {"text": "https://weixin.qq.com/sph/EXPIRED01"})
            _, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            snap = self._wait_done(req, started["id"])
            self.assertEqual(snap["rows"][0]["id"], "18002")

            _, plan = req("/api/tasks/plan", {"jobId": started["id"], "ids": ["18002"], "mode": "video"})
            status, dl_started = req("/api/tasks/start", {"ticket": plan["ticket"], "agreed": True})
            self.assertEqual(status, 200)
            batch = app.batch_jobs[dl_started["batchId"]]
            self.assertTrue(batch.done.wait(8))
            item = batch.snapshot()["items"][0]
            self.assertEqual(item["step"], "done", batch.snapshot())
            self.assertEqual(fake_api.parse_urls, [
                "https://weixin.qq.com/sph/EXPIRED01",
                "https://weixin.qq.com/sph/EXPIRED01",
            ])
            self.assertEqual(len(fake_api.created_objects), 2)
            self.assertIn("重试-", fake_api.created_objects[1]["download_dir"])
            self.assertEqual(
                fake_api.created_objects[1]["content"]["objectDesc"]["media"][0]["url"],
                f"https://finder.video.qq.com/{fresh_marker}",
            )

        listed = req("/api/tasks")[1]["tasks"]
        written_texts = [p.read_text(encoding="utf-8") for p in self.root.rglob("*.json")]
        written_texts.extend([
            json.dumps(listed, ensure_ascii=False),
            log_path.read_text(encoding="utf-8") if log_path.is_file() else "",
        ])
        for marker in ("SECRET_SIGNED_URL_XYZ", fresh_marker, "SECRET_DECODE_KEY_XYZ"):
            for text in written_texts:
                self.assertNotIn(marker, text)

    def test_l7_expired_memory_download_refreshes_via_share_link_once(self):
        self._assert_expired_memory_download_refreshes(
            "HTTP 403 Forbidden（模拟临时地址过期）",
            "FRESH_SIGNED_URL_AFTER_403",
        )

    def test_l7_http_410_memory_download_refreshes_via_share_link(self):
        self._assert_expired_memory_download_refreshes(
            "HTTP 410 Gone",
            "FRESH_SIGNED_URL_AFTER_410",
        )

    def test_l11_startup_disconnect_still_exposes_copyable_failed_links(self):
        class OfflineChannelsApi:
            def channels_connected(self):
                return False

        app = self._make_app(api_factory=lambda: OfflineChannelsApi())
        req, _owner = self._pair(app)
        stop_mock = mock.Mock(return_value={"全部正常": True})
        with mock.patch.object(workbench, "FIRST_WECHAT_WAIT_SECONDS", 0.05), \
                mock.patch.object(workbench, "REPEAT_WECHAT_WAIT_SECONDS", 0.05), \
                mock.patch.object(service, "runtime_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "start", return_value={"下载器意外退出时自动恢复网络": True, "pid": 1}), \
                mock.patch.object(service, "stop_verified", stop_mock), \
                mock.patch.object(service, "pid_alive", return_value=True):
            _, offer = req("/api/links/consent", {
                "text": "https://example.com/bad-link\nhttps://weixin.qq.com/sph/NO_CONN_1\nhttps://weixin.qq.com/sph/NO_CONN_2",
            })
            _, started = req("/api/links/start", {"ticket": offer["ticket"], "agreed": True})
            snap = self._wait_done(req, started["id"])

        stop_mock.assert_called_once()
        self.assertTrue(snap["done"])
        self.assertEqual(snap["mode"], "links")
        self.assertTrue(snap["error"])
        self.assertEqual(snap["failedLinks"], [
            {"url": "https://example.com/bad-link", "reason": "认不出来"},
            {"url": "https://weixin.qq.com/sph/NO_CONN_1", "reason": "微信没连上"},
            {"url": "https://weixin.qq.com/sph/NO_CONN_2", "reason": "微信没连上"},
        ])
