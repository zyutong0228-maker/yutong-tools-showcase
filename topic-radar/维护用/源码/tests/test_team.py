"""V1.3.0 团队选题离线测试；公共电脑和上传请求都用临时目录或模拟实现。"""

import importlib.util
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import sys
HELPER = Path(__file__).resolve().parents[1] / "helper"
sys.path.insert(0, str(HELPER))


def setUpModule():
    import no_gui_guard
    no_gui_guard.install()
    global team, workbench, site
    import team
    import workbench
    spec = importlib.util.spec_from_file_location("wxc_team_site_under_test", HELPER / "site.py")
    site = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(site)


def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()


def work(work_id="w1"):
    return {
        "id": work_id, "date": "2026-12-01", "published": "2026-12-01T08:00:00+08:00",
        "blogger": "示例机构示例博主A哦", "bloggerUsername": "v2_test@finder",
        "desc": "广州小升初民校摇号规则与报名材料说明", "shortTitle": "民校摇号新规",
        "title": "民校摇号新规", "coverUrl": "https://qpic.cn/example/cover.jpg",
        "tags": ["#广州小升初", "#升学规划"], "keywords": ["升学"], "hitCount": 1,
        "duration": 95, "forward": 1200, "fav": 300, "like": 800, "comment": 40,
    }


class MemoryConnection:
    def __init__(self, incoming, local="192.168.1.50"):
        self.incoming = io.BytesIO(incoming)
        self.output = io.BytesIO()
        self.local = local

    def getsockname(self):
        return self.local, 8765

    def settimeout(self, _seconds):
        pass

    def makefile(self, *_args):
        return self.incoming

    def sendall(self, data):
        self.output.write(data)


class StoreMixin:
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory(prefix="wxc-team-test-"))
        self.root = Path(self.temp) / "public"
        self.now = [1765000000.0]
        self.free = [100 * 1024**3]
        self.store = team.TeamStore(
            self.root, clock=lambda: self.now[0], free_bytes=lambda: self.free[0],
        )
        self.sessions = {
            name: self.store.colleague_session(name, [f"账号{letter}"])
            for name, letter in (("同事A", "A"), ("同事B", "B"), ("同事C", "C"), ("同事D", "D"), ("同事E", "E"), ("同事F", "F"))
        }
        self.password_patch = mock.patch.object(team, "PASSWORD_ITERATIONS", 1000)
        self.password_patch.start()
        self.addCleanup(self.password_patch.stop)

    def session(self, name="同事A"):
        return self.store.authenticate(self.sessions[name]["token"])

    def submit(self, work_id="w1", name="同事A", content=b"0123456789", script="口播稿"):
        metadata = {
            "work": work(work_id), "account": self.session(name)["accounts"][0],
            "title": "选题标题", "note": "选题说明",
            "script": script, "videoSize": len(content), "cover": "",
        }
        upload_id = self.store.prepare(self.session(name), metadata)
        return self.store.upload_video(self.session(name), upload_id, io.BytesIO(content), len(content))


class LocalStoreTests(unittest.TestCase):
    def test_add_duplicate_restart_and_no_sensitive_video_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            store = team.LocalTeamStore(temp)
            store.save_identity("colleague", "同事A", "device-token", ["普娃号", "牛娃号"])
            added, _ = store.add("同事A", work(), "关键词_升学")
            self.assertTrue(added)
            added, _ = store.add("同事A", work(), "关键词_升学")
            self.assertFalse(added)
            store.update("同事A", "w1", "我的标题", "我的说明", account="牛娃号")
            reopened = team.LocalTeamStore(temp)
            rows = reopened.list("同事A")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "我的标题")
            self.assertEqual(rows[0]["note"], "我的说明")
            self.assertEqual(rows[0]["account"], "牛娃号")
            self.assertEqual(reopened.identity()["name"], "同事A")
            raw = (Path(temp) / "团队选题预选.json").read_text(encoding="utf-8")
            for forbidden in ("videoUrl", "decodeKey", "encfilekey", "临时地址", "解密"):
                self.assertNotIn(forbidden, raw)
            self.assertEqual(reopened.list("同事B"), [])
            with self.assertRaises(team.TeamError):
                reopened.add("同事A", {**work("w2"), "videoUrl": "https://secret/video"}, "关键词_升学")

    def test_interrupted_upload_recovers_as_retryable(self):
        with tempfile.TemporaryDirectory() as temp:
            store = team.LocalTeamStore(temp)
            store.add("同事A", work(), "关键词_升学")
            store.begin("同事A", ["w1"])
            store.mark("同事A", "w1", "uploading")
            reopened = team.LocalTeamStore(temp)
            item = reopened.get("同事A", "w1")
            self.assertEqual(item["uploadStatus"], "failed")
            self.assertEqual(item["failedStage"], "upload")


class TeamStoreTests(StoreMixin, unittest.TestCase):
    def test_profile_required_duplicate_modify_and_persist(self):
        with self.assertRaisesRegex(team.TeamError, "名字"):
            self.store.colleague_session("", ["普娃号"])
        with self.assertRaisesRegex(team.TeamError, "至少"):
            self.store.colleague_session("新同事", [])
        with self.assertRaisesRegex(team.TeamError, "已经有人叫这个名字"):
            self.store.colleague_session("同事A", ["另一个号"])
        session = self.store.colleague_session("新同事", ["新号"])
        self.sessions["新同事"] = session
        record = self.submit("profile-work", "新同事")
        self.store.update_profile(session["token"], "改名同事", ["甲号", "乙号"])
        reopened = team.TeamStore(self.root)
        identity = reopened.authenticate(session["token"])
        self.assertEqual(identity["name"], "改名同事")
        self.assertEqual(identity["accounts"], ["甲号", "乙号"])
        self.assertEqual(reopened.get_record({"role": "leader", "name": "领导"}, record["id"])["submitter"], "改名同事")

    def test_filters_only_include_people_and_accounts_in_records(self):
        leader = {"role": "leader", "name": "领导"}
        empty = self.store.list_records(leader)
        self.assertEqual(empty["names"], [])
        self.assertEqual(empty["accounts"], [])
        self.submit("person-a", "同事A")
        self.submit("person-b", "同事B")
        result = self.store.list_records(leader)
        self.assertEqual(result["names"], ["同事A", "同事B"])
        self.assertEqual(result["accounts"], ["账号A", "账号B"])
        self.assertNotIn("同事C", result["names"])
        self.assertEqual([item["work"]["id"] for item in self.store.list_records(leader, person="同事A")["records"]], ["person-a"])
        self.assertEqual([item["work"]["id"] for item in self.store.list_records(leader, account="账号B")["records"]], ["person-b"])

    def test_leader_password_hash_wrong_ten_lock_and_reset(self):
        with self.assertRaises(team.TeamError):
            self.store.leader_session("", "")
        with self.assertRaises(team.TeamError):
            self.store.leader_session("a", "b")
        # M1: 口令不设最少字数限制，1 个字非空即可设置并登录
        short_session = self.store.leader_session("8", "8")
        self.assertEqual(short_session["role"], "leader")
        self.store.password_file.unlink()
        session = self.store.leader_session("correct-horse", "correct-horse")
        self.assertEqual(session["role"], "leader")
        password_text = self.store.password_file.read_text(encoding="utf-8")
        self.assertNotIn("correct-horse", password_text)
        saved = json.loads(password_text)
        self.assertTrue(saved["salt"])
        self.assertNotEqual(saved["digest"], "correct-horse")
        for index in range(9):
            with self.assertRaises(team.TeamError) as caught:
                self.store.leader_session("wrong-password")
            self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(team.TeamError) as caught:
            self.store.leader_session("wrong-password")
        self.assertEqual(caught.exception.status, 429)
        with self.assertRaises(team.TeamError) as caught:
            self.store.leader_session("correct-horse")
        self.assertEqual(caught.exception.status, 429)
        self.assertNotIn("correct-horse", self.store.password_file.read_text(encoding="utf-8"))
        self.now[0] += 301
        self.assertEqual(self.store.leader_session("correct-horse")["role"], "leader")
        old_token = session["token"]
        self.store.password_file.unlink()
        self.store.leader_session("new-password", "new-password")
        with self.assertRaises(team.TeamError) as caught:
            self.store.authenticate(old_token)
        self.assertEqual(caught.exception.status, 401)

    def test_duplicate_other_rejected_and_permissions(self):
        record = self.submit("same-work", "同事A")
        with self.assertRaisesRegex(team.TeamError, "已经交过") as caught:
            self.submit("same-work", "同事A")
        self.assertEqual(caught.exception.code, "own_duplicate")
        with self.assertRaisesRegex(team.TeamError, "同事A已经交过") as caught:
            self.submit("same-work", "同事B")
        self.assertEqual(caught.exception.code, "other_duplicate")
        with self.assertRaises(team.TeamError) as caught:
            self.store.decide(self.session("同事B"), record["id"], "confirmed")
        self.assertEqual(caught.exception.status, 403)
        leader = {"role": "leader", "name": "领导"}
        self.store.decide(leader, record["id"], "rejected", "不适合")
        with self.assertRaisesRegex(team.TeamError, "已驳回，不能再提交"):
            self.submit("same-work", "同事A")
        own = self.store.list_records(self.session("同事A"))["records"]
        other = self.store.list_records(self.session("同事B"))["records"]
        self.assertEqual(len(own), 1)
        self.assertEqual(other, [])
        with self.assertRaises(team.TeamError):
            self.store.get_record(self.session("同事B"), record["id"])

    def test_capacity_interrupted_upload_and_path_traversal(self):
        with self.assertRaises(team.TeamError) as caught:
            self.store.prepare(self.session(), {
                "work": work(), "account": "账号A", "title": "", "note": "", "script": "稿", "videoSize": team.MAX_VIDEO_BYTES + 1,
            })
        self.assertEqual(caught.exception.code, "video_too_large")
        self.free[0] = team.MIN_FREE_BYTES - 1
        with self.assertRaises(team.TeamError) as caught:
            self.store.prepare(self.session(), {
                "work": work(), "account": "账号A", "title": "", "note": "", "script": "稿", "videoSize": 10,
            })
        self.assertEqual(caught.exception.code, "space_full")
        self.free[0] = 100 * 1024**3
        with self.assertRaises(team.TeamError):
            self.store.prepare(self.session(), {
                "work": work(), "account": "账号A", "title": "", "note": "", "script": "稿", "videoSize": 10,
                "filename": "../../outside.mp4",
            })
        upload_id = self.store.prepare(self.session(), {
            "work": work(), "account": "账号A", "title": "", "note": "", "script": "稿", "videoSize": 10,
        })
        with self.assertRaisesRegex(team.TeamError, "上传中断"):
            self.store.upload_video(self.session(), upload_id, io.BytesIO(b"1234"), 10)
        self.assertEqual(list(self.store.temp_dir.glob(".upload-*.tmp")), [])
        self.assertEqual(self.store.list_records(self.session())["records"], [])
        record = self.store.upload_video(self.session(), upload_id, io.BytesIO(b"0123456789"), 10)
        self.assertTrue((self.store.videos_dir / (record["id"] + ".mp4")).is_file())
        with self.assertRaises(team.TeamError):
            self.store.media_path({"role": "leader", "name": "领导"}, "../outside", "video")
        self.assertFalse((Path(self.temp) / "outside.mp4").exists())

    def test_retention_reject_cleanup_and_restart(self):
        first = self.submit("old", content=b"old-video")
        second = self.submit("reject", content=b"reject-video")
        leader = {"role": "leader", "name": "领导"}
        self.store.decide(leader, second["id"], "rejected", "不拍")
        self.assertFalse((self.store.videos_dir / (second["id"] + ".mp4")).exists())
        rejected = self.store.get_record(leader, second["id"])
        self.assertEqual(rejected["reason"], "不拍")
        self.assertEqual(rejected["script"], "")
        self.now[0] += 29 * 86400
        self.store.cleanup()
        self.assertFalse((self.store.videos_dir / (first["id"] + ".mp4")).exists())
        expired = self.store.get_record(leader, first["id"])
        self.assertTrue(expired["videoExpired"])
        self.assertEqual(expired["videoExpiredReason"], "视频已过期清理")
        reopened = team.TeamStore(self.root, clock=lambda: self.now[0])
        self.assertEqual(len(reopened.list_records(leader)["records"]), 2)

    def test_contacts_removed_and_public_record_has_no_paths(self):
        record = self.submit(script="联系我 13800138000，微信 abcdef，继续讲正文")
        self.assertNotIn("13800138000", record["script"])
        self.assertIn("继续讲正文", record["script"])
        serialized = json.dumps(record, ensure_ascii=False)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn("videoName", record)
        self.assertNotIn("videoSha256", record)

    def test_stable_colleague_id_prevents_name_reuse_takeover(self):
        old_session = self.store.colleague_session("可复用名", ["号1"])
        meta = {
            "work": work("id-keep"), "account": "号1", "title": "", "note": "",
            "script": "原主人的稿子", "videoSize": 5, "cover": "",
        }
        up = self.store.prepare(self.store.authenticate(old_session["token"]), meta)
        rec = self.store.upload_video(self.store.authenticate(old_session["token"]), up, io.BytesIO(b"12345"), 5)
        self.assertNotIn("submitterId", rec)
        # 改名后仍能看自己历史记录，且列表显示新名字
        renamed = self.store.update_profile(old_session["token"], "改名后", ["号1"])
        self.assertEqual(renamed["colleagueId"], old_session["colleagueId"])
        own_after_rename = self.store.list_records(self.store.authenticate(old_session["token"]))["records"]
        self.assertEqual([r["id"] for r in own_after_rename], [rec["id"]])
        self.assertEqual(own_after_rename[0]["submitter"], "改名后")
        # 撤销旧登录并换另一人注册同名「改名后」，新登记看不到旧记录也不能查详情，且判重提示他人已交
        self.store.revoke(old_session["token"])
        impostor = self.store.colleague_session("改名后", ["号2"])
        impostor_auth = self.store.authenticate(impostor["token"])
        self.assertEqual(self.store.list_records(impostor_auth)["records"], [])
        with self.assertRaises(team.TeamError):
            self.store.get_record(impostor_auth, rec["id"])
        status = self.store.work_status(impostor_auth, ["id-keep"])["id-keep"]
        self.assertEqual(status["state"], "other_duplicate")

    def test_reject_write_failure_keeps_video_and_delete_failure_recovers_on_cleanup(self):
        rec = self.submit("rej-safe", content=b"keep-me")
        video_path = self.store.videos_dir / (rec["id"] + ".mp4")
        leader = {"role": "leader", "name": "领导"}
        # 1) 写记录失败时，不提前删除视频，记录仍是 pending
        with mock.patch.object(team, "atomic_write_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.decide(leader, rec["id"], "rejected", "写失败测试")
        self.assertTrue(video_path.is_file())
        self.assertEqual(self.store.get_record(leader, rec["id"])["status"], "pending")
        # 2) 记录写成功但删文件失败时，状态为 rejected，随后 cleanup 补删并清掉标记
        with mock.patch.object(self.store, "_try_delete_record_files", return_value=False):
            rejected = self.store.decide(leader, rec["id"], "rejected", "删失败后补清")
        self.assertEqual(rejected["status"], "rejected")
        self.assertTrue(video_path.is_file())
        self.assertTrue(self.store.get_record(leader, rec["id"]).get("pendingFileDelete"))
        self.store.cleanup()
        self.assertFalse(video_path.is_file())
        self.assertFalse(self.store.get_record(leader, rec["id"]).get("pendingFileDelete"))

    def test_cleanup_startup_clears_fresh_temps_and_preserves_active_uploads(self):
        stale = self.store.temp_dir / ".upload-stale.tmp"
        active = self.store.temp_dir / ".upload-active.tmp"
        stale.write_bytes(b"old")
        active.write_bytes(b"live")
        with self.store.pending_lock:
            self.store.active_temps.add(active.name)
        # 非启动清理保留不足 1 小时且仍在活跃中的文件
        self.store.cleanup(startup=False)
        self.assertTrue(stale.is_file())
        self.assertTrue(active.is_file())
        # 启动清理跳过活跃集合外的所有残留 .tmp（包括刚创建的）
        with self.store.pending_lock:
            self.store.active_temps.clear()
        self.store.cleanup(startup=True)
        self.assertFalse(stale.is_file())
        self.assertFalse(active.is_file())


class SiteHttpTests(StoreMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.listener = SimpleNamespace(
            host_header="company-mac.local:8765", company_origin="http://company-mac.local:8765", team_port=8765,
            team_store=self.store, team_media_tickets={}, team_ticket_lock=threading.Lock(), download_page=b"download",
            version_payload=b"{}",
        )

    def request(self, path, *, method="GET", host="company-mac.local:8765", client="192.168.1.20",
                local="192.168.1.50", token="", data=None, raw=None, headers=None):
        fields = {"Host": host, **(headers or {})}
        if token:
            fields["Authorization"] = "Bearer " + token
        body = b""
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            fields["Content-Type"] = "application/json"
        elif raw is not None:
            body = raw
            fields["Content-Type"] = "video/mp4"
        if data is not None or raw is not None:
            fields["Content-Length"] = str(len(body))
        request = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{key}: {value}\r\n" for key, value in fields.items()) + "\r\n"
        connection = MemoryConnection(request.encode("utf-8") + body, local=local)
        site.SiteHandler(connection, (client, 1234), self.listener)
        meta, response = connection.output.getvalue().split(b"\r\n\r\n", 1)
        status_code = int(meta.split()[1])
        if b"application/json" in meta and response:
            response = json.loads(response)
        return status_code, meta, response

    def test_numeric_host_only_team_and_lan_required(self):
        status, _, body = self.request("/team/", host="192.168.1.50:8765")
        self.assertEqual(status, 200)
        self.assertIn("团队选题", body.decode("utf-8"))
        self.assertEqual(self.request("/", host="192.168.1.50:8765")[0], 403)
        self.assertEqual(self.request("/team/", host="192.168.1.50:8765", client="8.8.8.8")[0], 403)
        self.assertEqual(self.request("/api/version", host="192.168.1.50:8765")[0], 403)

    def test_public_ipv6_in_same_lan_can_open_company_routes(self):
        client, local = "240e:1234:5678:abcd:8000::20", "240e:1234:5678:abcd::50"
        for path in ("/", "/api/version", "/team/"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, client=client, local=local)[0], 200)
        self.assertEqual(self.request("/", host="other.local:8765", client=client, local=local)[0], 403)

    def test_public_ipv6_in_different_subnet_is_denied(self):
        status, _, body = self.request("/", client="240e:1234:5678:abcc::20", local="240e:1234:5678:abcd::50")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "请从公司局域网访问。")

    def test_ipv4_mapped_public_address_is_denied(self):
        status, _, body = self.request("/", client="::ffff:8.8.8.8", local="::ffff:192.168.1.50")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "请从公司局域网访问。")

    def test_profile_http_validation_and_duplicate(self):
        status, _, _ = self.request("/api/team/session/colleague", method="POST", data={"name": "", "accounts": ["普娃号"]})
        self.assertEqual(status, 400)
        status, _, _ = self.request("/api/team/session/colleague", method="POST", data={"name": "新同事", "accounts": []})
        self.assertEqual(status, 400)
        status, _, _ = self.request("/api/team/session/colleague", method="POST", data={"name": "同事A", "accounts": ["普娃号"]})
        self.assertEqual(status, 409)
        status, _, leader = self.request("/api/team/session/leader", method="POST", data={"password": "abcdef", "confirmation": "abcdef"})
        self.assertEqual(status, 200)
        self.assertEqual(leader["role"], "leader")

    def test_http_sessions_permissions_and_range(self):
        status, _, colleague = self.request("/api/team/session/colleague", method="POST", data={"name": "网页同事", "accounts": ["网页号"]})
        self.assertEqual(status, 200)
        status, _, leader = self.request("/api/team/session/leader", method="POST", data={"password": "abcdef", "confirmation": "abcdef"})
        self.assertEqual(status, 200)
        record = self.submit(content=b"0123456789")
        status, _, denied = self.request("/api/team/decision", method="POST", token=colleague["token"], data={"id": record["id"], "decision": "confirmed"})
        self.assertEqual(status, 403)
        status, _, ticket = self.request("/api/team/media-ticket", method="POST", token=leader["token"], data={"id": record["id"], "kind": "video"})
        self.assertEqual(status, 200)
        status, meta, body = self.request(ticket["url"], token="", headers={"Range": "bytes=2-5"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"2345")
        self.assertIn(b"Content-Range: bytes 2-5/10", meta)
        status, _, page = self.request("/api/team/records", token=colleague["token"])
        self.assertEqual(status, 200)
        self.assertNotIn(str(self.root), json.dumps(page, ensure_ascii=False))

    def test_records_summary_pagination_scoped_filters_and_detail_endpoint(self):
        status, _, colleague_b = self.request("/api/team/session/colleague", method="POST", data={"name": "乙同事", "accounts": ["乙号"]})
        self.assertEqual(status, 200)
        status, _, leader = self.request("/api/team/session/leader", method="POST", data={"password": "1", "confirmation": "1"})
        self.assertEqual(status, 200)
        r1 = self.submit("p1", name="同事A", script="第一条口播稿正文")
        self.now[0] += 10
        r2 = self.submit("p2", name="同事A", script="第二条口播稿正文")
        self.now[0] += 10
        up_b = self.store.prepare(self.store.authenticate(colleague_b["token"]), {
            "work": work("p3"), "account": "乙号", "title": "", "note": "", "script": "乙的稿子", "videoSize": 3, "cover": "",
        })
        r3 = self.store.upload_video(self.store.authenticate(colleague_b["token"]), up_b, io.BytesIO(b"123"), 3)
        self.store.decide(self.store.authenticate(leader["token"]), r3["id"], "confirmed")

        # 列表默认只返回摘要（无 script，有 hasScript），且筛选人名/账号按当前审批标签计算
        status, _, p_pending = self.request("/api/team/records?status=pending&offset=0&limit=1", token=leader["token"])
        self.assertEqual(status, 200)
        self.assertEqual(len(p_pending["records"]), 1)
        self.assertTrue(p_pending["hasMore"])
        self.assertNotIn("script", p_pending["records"][0])
        self.assertTrue(p_pending["records"][0]["hasScript"])
        self.assertEqual(p_pending["names"], ["同事A"])
        self.assertEqual(p_pending["accounts"], ["账号A"])

        status, _, p_confirmed = self.request("/api/team/records?status=confirmed", token=leader["token"])
        self.assertEqual(p_confirmed["names"], ["乙同事"])
        self.assertEqual(p_confirmed["accounts"], ["乙号"])

        # 详情接口按需返回完整口播稿，且 TeamClient.records() 自动翻页拉全
        status, _, detail = self.request(f"/api/team/record?id={r1['id']}", token=leader["token"])
        self.assertEqual(status, 200)
        self.assertEqual(detail["record"]["script"], "第一条口播稿正文")
        seen_paths = []

        def fake_http(req, timeout=15):
            path_q = req.full_url.split("8765", 1)[1]
            seen_paths.append(path_q)
            code, _, payload = self.request(path_q, token=leader["token"])
            resp = io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            resp.status = code
            return resp

        client = team.TeamClient("http://company-mac.local:8765", token=leader["token"], requester=fake_http)
        with mock.patch.object(
            self.store, "list_records",
            wraps=lambda sess, st="", ps="", ac="", *, include_script=False, offset=0, limit=0: self.store.__class__.list_records(
                self.store, sess, st, ps, ac, include_script=include_script, offset=offset, limit=2 if limit else 0
            ),
        ):
            combined = client.records()
        self.assertEqual(len(combined["records"]), 3)
        self.assertEqual(len(seen_paths), 2)
        self.assertFalse(combined["hasMore"])


class FakeTeamClient:
    def __init__(self):
        self.registered = {"同事A": "token-A"}
        self.current_token = "token-A"
        self.submissions = []
        self.fail_upload = False
        self.states = {}

    def config(self):
        return {"leaderConfigured": False}

    def colleague_session(self, name, accounts, colleague_id="", resume_key=""):
        name, accounts = team.clean_profile(name, accounts)
        if name in self.registered:
            raise team.TeamError(409, "已经有人叫这个名字，加个字区分一下")
        token = "token-" + name
        self.registered[name] = token
        self.current_token = token
        return {
            "role": "colleague", "name": name, "accounts": accounts, "token": token,
            "colleagueId": colleague_id or ("col-" + name), "resumeKey": resume_key or ("rk-" + name),
        }

    def update_profile(self, name, accounts):
        name, accounts = team.clean_profile(name, accounts)
        if name in self.registered and self.registered[name] != self.current_token:
            raise team.TeamError(409, "已经有人叫这个名字，加个字区分一下")
        old_name = next(key for key, value in self.registered.items() if value == self.current_token)
        self.registered.pop(old_name)
        self.registered[name] = self.current_token
        return {"role": "colleague", "name": name, "accounts": accounts}

    def check_works(self, ids):
        return {work_id: self.states.get(work_id, {"state": "available", "message": ""}) for work_id in ids}

    def records(self):
        return {"records": self.submissions, "counts": {"pending": len(self.submissions), "confirmed": 0, "rejected": 0}}

    def submit(self, metadata, video_path):
        if self.fail_upload:
            raise team.TeamError(503, "模拟上传失败")
        if not Path(video_path).is_file():
            raise AssertionError("视频不存在")
        record = {"id": "submission-1", "work": metadata["work"], "account": metadata["account"], "status": "pending", "submitter": "同事A"}
        self.submissions.append(record)
        return record


class WorkbenchTeamTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory(prefix="wxc-local-team-"))
        root = Path(self.temp)
        self.material = root / "material"
        (self.material / "批次").mkdir(parents=True)
        (self.material / "批次" / "w1.mp4").write_bytes(b"fake-mp4")
        (self.material / "批次" / "w1-普通话稿.txt").write_text("完整口播稿", encoding="utf-8")
        self.client = FakeTeamClient()
        self.app = workbench.Workbench(
            root / "state", confirm=mock.Mock(return_value=True), asset_base_url="http://company-mac.local:8765",
            default_material_root=self.material, async_version_check=False,
            team_client_factory=lambda _base, _token: self.client,
        )
        self.app.local_team.save_identity("colleague", "同事A", "token-A", ["普娃号", "牛娃号"])

    def tearDown(self):
        for thread in list(self.app.team_upload_jobs.values()):
            thread.join(2)

    def add_preselection(self):
        self.app.local_team.add("同事A", work(), "批次", "普娃号")

    def task(self, step="done", with_script=True):
        files = {"视频": "批次/w1.mp4"}
        if with_script:
            files["普通话稿"] = "批次/w1-普通话稿.txt"
        return self.app.task_store().upsert("w1", {
            "步骤": step, "模式": "script", "结果文件": files,
            "失败原因": "模拟下载失败" if step == "failed" else "",
        }, radar_folder="批次")

    def wait_status(self, expected):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            item = self.app.local_team.get("同事A", "w1")
            if item["uploadStatus"] == expected:
                return item
            time.sleep(0.02)
        self.fail(f"状态没有变成 {expected}: {self.app.local_team.get('同事A', 'w1')}")

    def test_existing_video_and_script_submit_then_retry_only_upload(self):
        self.add_preselection()
        self.task()
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.assertEqual(self.wait_status("submitted")["submissionId"], "submission-1")
        self.assertEqual(len(self.client.submissions), 1)
        self.assertEqual(self.client.submissions[0]["work"]["id"], "w1")

    def test_missing_script_and_download_failure_do_not_upload(self):
        self.add_preselection()
        self.task(with_script=False)
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.assertEqual(self.wait_status("failed")["failedStage"], "download")
        self.assertEqual(self.client.submissions, [])
        self.task(step="failed")
        self.app.local_team.mark("同事A", "w1", "queued")
        self.app.sync_team_uploads()
        self.assertEqual(self.app.local_team.get("同事A", "w1")["failedStage"], "download")
        self.assertEqual(self.client.submissions, [])

    def test_upload_failure_can_retry_without_making_new_download(self):
        self.add_preselection()
        self.task()
        self.client.fail_upload = True
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.assertEqual(self.wait_status("failed")["failedStage"], "upload")
        self.client.fail_upload = False
        before = self.app.task_store().get("w1", radar_folder="批次")["更新时间"]
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.wait_status("submitted")
        after = self.app.task_store().get("w1", radar_folder="批次")["更新时间"]
        self.assertEqual(before, after)
        self.assertEqual(len(self.client.submissions), 1)

    def test_remote_duplicate_blocks_begin(self):
        self.add_preselection()
        self.task()
        self.client.states["w1"] = {"state": "own_rejected", "message": "已驳回，不能再提交"}
        with self.assertRaises(workbench.RequestError):
            self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.assertEqual(self.client.submissions, [])
        self.assertEqual(self.app.local_team.get("同事A", "w1")["uploadStatus"], "ready")

    def test_choose_identity_and_leader_cannot_use_colleague_actions(self):
        config = self.app.team_choose_colleague("owner", {"name": "同事B", "accounts": ["牛娃号"]})
        self.assertEqual(config["identity"]["name"], "同事B")
        self.app.local_team.add("同事B", work("w1"), "批次", "牛娃号")
        self.app.local_team.add("同事B", work("w_done"), "批次", "牛娃号")
        self.app.local_team.mark("同事B", "w_done", "submitted", submission_id="sub-done")
        # M5: 唯一负责账号换成新账号后，未提交预选自动切到新资料第一个账号，已提交历史保留原账号
        updated = self.app.team_update_profile("owner", {"name": "同事B2", "accounts": ["新唯一号"]})
        self.assertEqual(updated["identity"]["name"], "同事B2")
        self.assertEqual(updated["identity"]["accounts"], ["新唯一号"])
        pre_row = self.app.local_team.get("同事B2", "w1")
        self.assertEqual(pre_row["account"], "新唯一号")
        self.assertEqual(self.app.local_team.get("同事B2", "w_done")["account"], "牛娃号")
        # 已有稿件仍能用新账号正常上传
        self.task()
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            row = self.app.local_team.get("同事B2", "w1")
            if row["uploadStatus"] == "submitted":
                break
            time.sleep(0.02)
        self.assertEqual(self.app.local_team.get("同事B2", "w1")["uploadStatus"], "submitted")
        self.assertEqual(self.client.submissions[-1]["account"], "新唯一号")
        # M5: team_preselection 返回中，已提交保留原账号，未提交为新账号
        pre_list = self.app.team_preselection("owner")["items"]
        by_id = {row["work"]["id"]: row for row in pre_list}
        self.assertEqual(by_id["w_done"]["account"], "牛娃号")
        self.assertEqual(by_id["w1"]["account"], "新唯一号")
        with self.assertRaises(workbench.RequestError):
            self.app.team_choose_colleague("owner", {"name": "同事A", "accounts": ["普娃号"]})
        self.app.local_team.save_identity("leader", "领导", "")
        with self.assertRaises(workbench.RequestError):
            self.app.team_add_preselection("owner", {"work": work(), "radarFolder": "批次"})

    def _make_site_client_factory(self, store, fail_predicate=None, drop_response_predicate=None):
        listener = SimpleNamespace(
            host_header="company-mac.local:8765", company_origin="http://company-mac.local:8765", team_port=8765,
            team_store=store, team_media_tickets={}, team_ticket_lock=threading.Lock(), download_page=b"download",
        )

        def call_site(req, timeout=15):
            if fail_predicate and fail_predicate(req):
                raise team.TeamError(503, "模拟公共电脑暂时不可达")
            path_q = req.full_url.split("8765", 1)[1]
            raw_data = req.data
            body = raw_data.read() if hasattr(raw_data, "read") else (raw_data or b"")
            headers = dict(req.header_items())
            headers.setdefault("Host", "company-mac.local:8765")
            if body:
                headers.setdefault("Content-Length", str(len(body)))
            raw_req = f"{req.get_method()} {path_q} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
            conn = MemoryConnection(raw_req.encode("utf-8") + body)
            site.SiteHandler(conn, ("192.168.1.30", 1234), listener)
            if drop_response_predicate and drop_response_predicate(req):
                raise team.TeamError(503, "模拟公共电脑处理完但回复途中断线")
            meta, resp_body = conn.output.getvalue().split(b"\r\n\r\n", 1)
            resp = io.BytesIO(resp_body)
            resp.status = int(meta.split()[1])
            return resp

        return lambda base, tok: team.TeamClient(base, tok, requester=call_site)

    def test_colleague_to_leader_and_back_preserves_colleague_id_and_submissions(self):
        # M2: 用真实 TeamStore + SiteHandler + Workbench 联测切到领导再切回同事
        store = team.TeamStore(Path(self.temp) / "public-m2", free_bytes=lambda: 100 * 1024**3)
        factory = self._make_site_client_factory(store)
        dev1 = workbench.Workbench(
            Path(self.temp) / "state-dev1", confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory,
        )
        dev2 = workbench.Workbench(
            Path(self.temp) / "state-dev2", confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory,
        )
        self.addCleanup(dev1.close)
        self.addCleanup(dev2.close)

        dev1.team_choose_colleague("owner", {"name": "同事甲", "accounts": ["甲号"]})
        cid1 = dev1.local_team.identity()["colleagueId"]
        (self.material / "批次" / "m2-1.mp4").write_bytes(b"mp4-1")
        (self.material / "批次" / "m2-1-普通话稿.txt").write_text("稿一", encoding="utf-8")
        (self.material / "批次" / "m2-2.mp4").write_bytes(b"mp4-2")
        (self.material / "批次" / "m2-2-普通话稿.txt").write_text("稿二", encoding="utf-8")
        for wid in ("m2-1", "m2-2"):
            dev1.team_add_preselection("owner", {"work": work(wid), "radarFolder": "批次", "account": "甲号"})
            dev1.task_store().upsert(wid, {
                "步骤": "done", "模式": "script",
                "结果文件": {"视频": f"批次/{wid}.mp4", "普通话稿": f"批次/{wid}-普通话稿.txt"},
            }, radar_folder="批次")
        dev1.team_begin_uploads("owner", {"ids": ["m2-1", "m2-2"]})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if len(dev1.team_submissions("owner")["records"]) == 2:
                break
            time.sleep(0.02)
        self.assertEqual(len(dev1.team_submissions("owner")["records"]), 2)

        # 同事切到领导，此时另一台设备以同名登记也看不到这两条记录
        dev1.team_choose_leader("owner")
        self.assertEqual(dev1.local_team.saved_colleague()["colleagueId"], cid1)
        dev2.team_choose_colleague("owner", {"name": "同事甲", "accounts": ["乙号"]})
        self.assertNotEqual(dev2.local_team.identity()["colleagueId"], cid1)
        self.assertEqual(dev2.team_submissions("owner")["records"], [])
        dev2.team_choose_leader("owner")

        # 第一台设备切回同事，恢复原 colleagueId，原「已提交」2 条照常出现
        dev1.team_choose_colleague("owner", {"name": "同事甲", "accounts": ["甲号"]})
        self.assertEqual(dev1.local_team.identity()["colleagueId"], cid1)
        self.assertEqual(
            {r["work"]["id"] for r in dev1.team_submissions("owner")["records"]},
            {"m2-1", "m2-2"},
        )

    def test_legacy_upgrade_switch_and_offline_revoke_recover_colleague_id(self):
        # M2 第 3 轮：1) 模拟旧版（无 savedColleague、无 同事 节/resumeKey）升级后切领导再切回，保留提交记录；
        # 2) 模拟切领导时公共电脑断连（旧登录未撤销），另一台同名仍被 409 拦截，本人恢复后可凭 resumeKey/resumeToken 切回不被 409 拦住
        store = team.TeamStore(Path(self.temp) / "public-m2-up", free_bytes=lambda: 100 * 1024**3)
        offline = [False]
        factory = self._make_site_client_factory(
            store, fail_predicate=lambda req: offline[0] and "/api/team/session/revoke" in req.full_url,
        )
        legacy_cid = "col_legacy01"
        legacy_token = "legacy-secret-token"
        team.atomic_write_json(store.sessions_file, {
            "版本": 1,
            "设备": {
                store._token_digest(legacy_token): {
                    "role": "colleague", "name": "旧版同事", "accounts": ["旧号"],
                    "colleagueId": legacy_cid, "createdAt": "2026-12-04T10:00:00",
                },
            },
        })
        legacy_auth = store.authenticate(legacy_token, "colleague")
        up = store.prepare(legacy_auth, {
            "work": work("m2-legacy"), "account": "旧号", "title": "", "note": "",
            "script": "旧版稿件", "videoSize": 5, "cover": "",
        })
        store.upload_video(legacy_auth, up, io.BytesIO(b"12345"), 5)

        state_up = Path(self.temp) / "state-legacy"
        state_up.mkdir(parents=True, exist_ok=True)
        team.atomic_write_json(state_up / "团队选题身份.json", {
            "role": "colleague", "name": "旧版同事", "accounts": ["旧号"],
            "token": legacy_token, "colleagueId": legacy_cid,
        })
        dev_up = workbench.Workbench(
            state_up, confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory,
        )
        other = workbench.Workbench(
            Path(self.temp) / "state-other", confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory,
        )
        self.addCleanup(dev_up.close)
        self.addCleanup(other.close)

        # 旧版升级后直接切到领导 -> 服务端 revoke 自动补发 resumeKey 并写入 savedColleague -> 切回保留历史
        dev_up.team_choose_leader("owner")
        self.assertTrue(dev_up.local_team.saved_colleague()["resumeKey"])
        dev_up.team_choose_colleague("owner", {"name": "旧版同事", "accounts": ["旧号"]})
        self.assertEqual(dev_up.local_team.identity()["colleagueId"], legacy_cid)
        self.assertEqual([r["work"]["id"] for r in dev_up.team_submissions("owner")["records"]], ["m2-legacy"])

        # 断连测试：新同事断连切领导（旧会话仍在服务端），旁人同名仍报 409，本人重连后可切回且保留原记录
        other.team_choose_colleague("owner", {"name": "断连同事", "accounts": ["丙号"]})
        other_cid = other.local_team.identity()["colleagueId"]
        (self.material / "批次" / "m2-off.mp4").write_bytes(b"mp4-off")
        (self.material / "批次" / "m2-off-普通话稿.txt").write_text("断连稿", encoding="utf-8")
        other.team_add_preselection("owner", {"work": work("m2-off"), "radarFolder": "批次", "account": "丙号"})
        other.task_store().upsert("m2-off", {
            "步骤": "done", "模式": "script",
            "结果文件": {"视频": "批次/m2-off.mp4", "普通话稿": "批次/m2-off-普通话稿.txt"},
        }, radar_folder="批次")
        other.team_begin_uploads("owner", {"ids": ["m2-off"]})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not other.team_submissions("owner")["records"]:
            time.sleep(0.02)
        self.assertEqual(len(other.team_submissions("owner")["records"]), 1)

        offline[0] = True
        other.team_choose_leader("owner")
        offline[0] = False
        # 另一个没有恢复凭据的人不能冒用同一名字
        with self.assertRaises(workbench.RequestError) as caught:
            dev_up.team_choose_colleague("owner", {"name": "断连同事", "accounts": ["丁号"]})
        self.assertEqual(caught.exception.status, 409)
        # 本人恢复连接后切回同事不被自己的旧登录挡住，原提交照常可见
        other.team_choose_colleague("owner", {"name": "断连同事", "accounts": ["丙号"]})
        self.assertEqual(other.local_team.identity()["colleagueId"], other_cid)
        self.assertEqual([r["work"]["id"] for r in other.team_submissions("owner")["records"]], ["m2-off"])

    def test_legacy_switch_response_drop_and_failed_resume_never_creates_new_id(self):
        # M2 第 4 轮：
        # 1) 旧版升级切领导：/api/team/session/resume-key 服务端处理后回复丢包，不触发 revoke，重开后可凭 resumeToken 找回原提交；
        # 2) 旧版升级切领导：拿到 resumeKey 后 /api/team/session/revoke 服务端已注销但回复丢包，重开后仍凭本机保存的 resumeKey 找回原提交；
        # 3) 恢复凭据失效时报错 409 并保留原身份线索，不静默新建编号。
        def setup_legacy(tag, drop_route):
            store = team.TeamStore(Path(self.temp) / f"public-{tag}", free_bytes=lambda: 100 * 1024**3)
            dropping = [True]
            factory = self._make_site_client_factory(
                store,
                drop_response_predicate=lambda req: dropping[0] and drop_route in req.full_url,
            )
            legacy_cid = f"col_{tag}"
            legacy_token = f"tok-{tag}"
            team.atomic_write_json(store.sessions_file, {
                "版本": 1,
                "设备": {
                    store._token_digest(legacy_token): {
                        "role": "colleague", "name": f"旧同事-{tag}", "accounts": ["主号"],
                        "colleagueId": legacy_cid, "createdAt": "2026-12-04T10:00:00",
                    },
                },
            })
            auth = store.authenticate(legacy_token, "colleague")
            up = store.prepare(auth, {
                "work": work(f"w-{tag}"), "account": "主号", "title": "", "note": "",
                "script": "旧投稿件", "videoSize": 5, "cover": "",
            })
            store.upload_video(auth, up, io.BytesIO(b"12345"), 5)
            state_dir = Path(self.temp) / f"state-{tag}"
            state_dir.mkdir(parents=True, exist_ok=True)
            team.atomic_write_json(state_dir / "团队选题身份.json", {
                "role": "colleague", "name": f"旧同事-{tag}", "accounts": ["主号"],
                "token": legacy_token, "colleagueId": legacy_cid,
            })
            return store, factory, dropping, legacy_cid, state_dir

        # 场景 1：resume-key 回复丢包
        store1, factory1, drop1, cid1, dir1 = setup_legacy("drop-rk", "/api/team/session/resume-key")
        wb1 = workbench.Workbench(
            dir1, confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory1,
        )
        wb1.team_choose_leader("owner")
        self.assertTrue(wb1.local_team.saved_colleague()["resumeToken"])
        wb1.close()
        drop1[0] = False
        wb1_re = workbench.Workbench(
            dir1, confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory1,
        )
        self.addCleanup(wb1_re.close)
        wb1_re.team_choose_colleague("owner", {"name": "旧同事-drop-rk", "accounts": ["主号"]})
        self.assertEqual(wb1_re.local_team.identity()["colleagueId"], cid1)
        self.assertEqual([r["work"]["id"] for r in wb1_re.team_submissions("owner")["records"]], ["w-drop-rk"])

        # 场景 2：revoke 在服务端已注销，但回复在返回途中断线
        store2, factory2, drop2, cid2, dir2 = setup_legacy("drop-rev", "/api/team/session/revoke")
        wb2 = workbench.Workbench(
            dir2, confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory2,
        )
        wb2.team_choose_leader("owner")
        saved2 = wb2.local_team.saved_colleague()
        self.assertEqual(saved2["colleagueId"], cid2)
        self.assertTrue(saved2["resumeKey"])
        self.assertEqual(saved2["resumeToken"], "")
        self.assertEqual(store2._read_sessions()["设备"], {})
        wb2.close()
        drop2[0] = False
        wb2_re = workbench.Workbench(
            dir2, confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory2,
        )
        self.addCleanup(wb2_re.close)
        wb2_re.team_choose_colleague("owner", {"name": "旧同事-drop-rev", "accounts": ["主号"]})
        self.assertEqual(wb2_re.local_team.identity()["colleagueId"], cid2)
        self.assertEqual([r["work"]["id"] for r in wb2_re.team_submissions("owner")["records"]], ["w-drop-rev"])

        # 场景 3：恢复凭据失效时，明确报 409 拒绝并保留原 savedColleague 线索，绝不静默分配新编号
        wb2_re.team_choose_leader("owner")
        expected_saved = wb2_re.local_team.saved_colleague()
        store2.sessions_file.unlink(missing_ok=True)
        with self.assertRaises(workbench.RequestError) as caught:
            wb2_re.team_choose_colleague("owner", {"name": "旧同事-drop-rev", "accounts": ["主号"]})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(wb2_re.local_team.identity()["role"], "leader")
        self.assertEqual(wb2_re.local_team.saved_colleague(), expected_saved)

    def test_profile_change_while_queued_keeps_all_three_views_consistent(self):
        # M5 第 3 轮：选题排队下载中改资料替换唯一负责账号，上传完成后「我的预选」「已提交」与领导端三处均显示新账号
        store = team.TeamStore(Path(self.temp) / "public-m5", free_bytes=lambda: 100 * 1024**3)
        factory = self._make_site_client_factory(store)
        app = workbench.Workbench(
            Path(self.temp) / "state-m5", confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=factory,
        )
        self.addCleanup(app.close)

        app.team_choose_colleague("owner", {"name": "同事M5", "accounts": ["原负责号"]})
        (self.material / "批次" / "m5q.mp4").write_bytes(b"mp4-m5q")
        (self.material / "批次" / "m5q-普通话稿.txt").write_text("M5 排队换号口播稿", encoding="utf-8")
        app.team_add_preselection("owner", {"work": work("m5q"), "radarFolder": "批次", "account": "原负责号"})
        app.task_store().upsert("m5q", {"步骤": "downloading", "模式": "script", "结果文件": {}}, radar_folder="批次")
        app.team_begin_uploads("owner", {"ids": ["m5q"]})
        self.assertEqual(app.local_team.get("同事M5", "m5q")["uploadStatus"], "processing")

        # 排队期间修改资料：撤销「原负责号」，只保留「新负责号」
        app.team_update_profile("owner", {"name": "同事M5", "accounts": ["新负责号"]})
        pre_mid = app.team_preselection("owner")["items"][0]
        self.assertEqual(pre_mid["account"], "新负责号")

        # 模拟下载出稿完成并自动上传
        app.task_store().upsert("m5q", {
            "步骤": "done", "模式": "script",
            "结果文件": {"视频": "批次/m5q.mp4", "普通话稿": "批次/m5q-普通话稿.txt"},
        }, radar_folder="批次")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.sync_team_uploads()
            item = app.local_team.get("同事M5", "m5q")
            if item and item["uploadStatus"] == "submitted":
                break
            time.sleep(0.02)
        pre_done = app.team_preselection("owner")["items"][0]
        submitted = app.team_submissions("owner")["records"]
        leader_rows = store.list_records({"role": "leader", "name": "领导"})["records"]
        self.assertEqual(pre_done["uploadStatus"], "submitted")
        self.assertEqual(pre_done["account"], "新负责号")
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["account"], "新负责号")
        self.assertEqual(len(leader_rows), 1)
        self.assertEqual(leader_rows[0]["account"], "新负责号")

    def test_two_download_batches_enqueue_and_run_sequentially_on_real_workbench(self):
        # M4: 真实 Workbench 接口测试：第一批还在下载时，第二批点同意也能入队并依次执行
        for folder, wid in (("批次1", "wb1"), ("批次2", "wb2")):
            folder_dir = self.material / folder
            folder_dir.mkdir(parents=True, exist_ok=True)
            (folder_dir / "雷达结果.json").write_text(json.dumps({
                "作品": {wid: {"作品ID": wid, "博主": "示例博主A", "封面标题": wid, "发布日期": "2026-12-01"}},
            }, ensure_ascii=False), encoding="utf-8")
            self.app.local_team.add("同事A", work(wid), folder, "普娃号")

        b1_started = threading.Event()
        b1_release = threading.Event()
        run_order = []

        def fake_batch_run(batch):
            try:
                wid = batch.ordered_ids[0]
                folder = batch.rel_folder
                if folder == "批次1":
                    run_order.append("b1_start")
                    b1_started.set()
                    b1_release.wait(5)
                else:
                    run_order.append("b2_start")
                mp4_rel = f"{folder}/{wid}.mp4"
                txt_rel = f"{folder}/{wid}-普通话稿.txt"
                (self.material / mp4_rel).write_bytes(b"mp4")
                (self.material / txt_rel).write_text("整理后的稿子", encoding="utf-8")
                batch.task_store.upsert(wid, {
                    "步骤": "done", "模式": "script",
                    "结果文件": {"视频": mp4_rel, "普通话稿": txt_rel},
                }, radar_folder=folder)
                batch._update_item(wid, step="done", progress=100, files={"视频": mp4_rel, "普通话稿": txt_rel})
                run_order.append(f"{folder}_done")
            finally:
                with batch._lock:
                    batch.phase = "done"
                    batch.stage = "处理结束"
                batch.done.set()

        with mock.patch.object(workbench.tasks, "asr_tools_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(self.app, "ffmpeg_status", return_value={"ready": True, "missing": []}), \
                mock.patch.object(workbench.tasks.BatchTaskJob, "run", fake_batch_run):
            plan1 = self.app.plan_tasks("owner", {"radarFolder": "批次1", "ids": ["wb1"], "mode": "script", "quality": "standard", "draftLang": "mandarin"})
            self.assertTrue(plan1["needsNetwork"])
            started1 = self.app.start_tasks("owner", {"ticket": plan1["ticket"], "agreed": True})
            self.assertTrue(b1_started.wait(3))
            batch1 = self.app.batch_jobs[started1["batchId"]]
            self.assertFalse(batch1.done.is_set())

            # 第一批仍在下载时，第二批同意后也能成功入队（不报 409）且排在后面等待
            plan2 = self.app.plan_tasks("owner", {"radarFolder": "批次2", "ids": ["wb2"], "mode": "script", "quality": "standard", "draftLang": "mandarin"})
            self.assertTrue(plan2["needsNetwork"])
            started2 = self.app.start_tasks("owner", {"ticket": plan2["ticket"], "agreed": True})
            batch2 = self.app.batch_jobs[started2["batchId"]]
            self.app.team_begin_uploads("owner", {"ids": ["wb1", "wb2"]})
            time.sleep(0.15)
            self.assertNotIn("b2_start", run_order)

            b1_release.set()
            self.assertTrue(batch1.done.wait(5))
            self.assertTrue(batch2.done.wait(5))

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.sync_team_uploads()
            r1 = self.app.local_team.get("同事A", "wb1")["uploadStatus"]
            r2 = self.app.local_team.get("同事A", "wb2")["uploadStatus"]
            if r1 == "submitted" and r2 == "submitted":
                break
            time.sleep(0.02)
        self.assertEqual(self.app.local_team.get("同事A", "wb1")["uploadStatus"], "submitted")
        self.assertEqual(self.app.local_team.get("同事A", "wb2")["uploadStatus"], "submitted")
        self.assertEqual(run_order, ["b1_start", "批次1_done", "b2_start", "批次2_done"])

    def test_preselection_and_submissions_attach_local_frame_and_video_flags(self):
        # 修改单 4：预选与已提交都按本机是否存在视频返回 hasVideo / framePath / frameUrl，只留稿子时 hasVideo 为 False
        (self.material / "批次" / "w_full.mp4").write_bytes(b"mp4-full")
        (self.material / "批次" / "w_full-视频画面.jpg").write_bytes(b"jpg-full")
        (self.material / "批次" / "w_full-普通话稿.txt").write_text("完整稿", encoding="utf-8")
        (self.material / "批次" / "w_script.txt").write_text("仅稿子", encoding="utf-8")

        self.app.local_team.add("同事A", work("w_full"), "批次", "普娃号")
        self.app.local_team.add("同事A", work("w_script"), "批次", "普娃号")
        self.app.local_team.add("同事A", work("w_none"), "批次", "普娃号")

        self.app.task_store().upsert("w_full", {
            "步骤": "done", "模式": "script",
            "结果文件": {
                "视频": "批次/w_full.mp4",
                "视频画面": "批次/w_full-视频画面.jpg",
                "普通话稿": "批次/w_full-普通话稿.txt",
            },
        }, radar_folder="批次")
        self.app.task_store().upsert("w_script", {
            "步骤": "done", "模式": "script",
            "结果文件": {
                "视频": "批次/w_deleted.mp4",
                "视频画面": "批次/w_deleted.jpg",
                "普通话稿": "批次/w_script.txt",
            },
        }, radar_folder="批次")

        items = {row["work"]["id"]: row for row in self.app.team_preselection("owner")["items"]}
        self.assertTrue(items["w_full"]["hasVideo"])
        self.assertTrue(items["w_full"]["hasScript"])
        self.assertEqual(items["w_full"]["framePath"], "批次/w_full-视频画面.jpg")
        self.assertTrue(items["w_full"]["frameUrl"].startswith("/api/media/stream?ticket="))

        self.assertFalse(items["w_script"]["hasVideo"])
        self.assertTrue(items["w_script"]["hasScript"])
        self.assertEqual(items["w_script"]["framePath"], "")
        self.assertEqual(items["w_script"]["frameUrl"], "")

        self.assertFalse(items["w_none"]["hasVideo"])
        self.assertFalse(items["w_none"]["hasScript"])
        self.assertEqual(items["w_none"]["framePath"], "")
        self.assertEqual(items["w_none"]["frameUrl"], "")

        self.client.submissions = [
            {"id": "sub-local", "work": work("w_full"), "account": "普娃号", "status": "pending", "submitter": "同事A", "hasScript": True},
            {"id": "sub-remote", "work": work("w_remote_only"), "account": "普娃号", "status": "confirmed", "submitter": "同事A", "hasScript": True},
        ]
        subs = {row["id"]: row for row in self.app.team_submissions("owner")["records"]}
        self.assertTrue(subs["sub-local"]["hasVideo"])
        self.assertTrue(subs["sub-local"]["hasScript"])
        self.assertEqual(subs["sub-local"]["framePath"], "批次/w_full-视频画面.jpg")
        self.assertTrue(subs["sub-local"]["frameUrl"].startswith("/api/media/stream?ticket="))
        self.assertTrue(subs["sub-local"]["taskKey"])
        self.assertFalse(subs["sub-remote"]["hasVideo"])
        self.assertTrue(subs["sub-remote"]["hasScript"])
        self.assertEqual(subs["sub-remote"]["frameUrl"], "")

    def test_mod4_frontend_contracts(self):
        root = HELPER.parents[2] / "工作台原型"
        team_css = (root / "团队选题.css").read_text(encoding="utf-8")
        local_js = (root / "团队选题-本机.js").read_text(encoding="utf-8")
        workbench_html = (root / "视频号选题工作台-原型.html").read_text(encoding="utf-8")
        leader_html = (root / "团队选题.html").read_text(encoding="utf-8")
        leader_js = (root / "团队选题-领导.js").read_text(encoding="utf-8")

        self.assertIn(".team-row .v-thumbs { width: 156px; flex: none; gap: 12px; }", team_css)
        self.assertIn(".team-row .v-metrics .team-metric { text-align: center; }", team_css)
        self.assertIn(".team-cover-duration { position: absolute; left: 4px; bottom: 4px;", team_css)
        self.assertIn(".team-submitted-filter { margin: 0 0 16px;", team_css)
        self.assertIn("看口播稿", local_js)
        self.assertIn("出口播稿", local_js)
        self.assertIn("视频画面", local_js)
        self.assertIn("data-team-preview", local_js)
        self.assertNotIn("data-team-view-script", local_js)

        self.assertIn("align-items: center; text-align: center;", workbench_html)
        self.assertIn("syncOpenVideoPreview", workbench_html)
        self.assertIn("startPreviewScript", workbench_html)
        self.assertIn("下载中 ${pct}%", workbench_html)
        self.assertIn("出稿中 ${pct}%", workbench_html)
        self.assertIn("#consent-modal, #dl-modal { z-index: 90; }", workbench_html)
        self.assertIn("#asr-repair-modal { z-index: 94; }", workbench_html)
        self.assertIn("#ai-key-modal { z-index: 95; }", workbench_html)

        self.assertNotIn('class="leader-filters"', leader_html)
        self.assertIn('id="team-filter-dropdowns"', leader_html)
        self.assertIn("scrollbar-width: none", leader_html)
        self.assertIn("::-webkit-scrollbar { display: none", leader_html)
        self.assertIn(".leader-script-scroll", leader_html)
        self.assertIn("max-height: 320px", leader_html)
        self.assertIn('"同事"', leader_js)
        self.assertIn('"账号"', leader_js)
        self.assertIn("renderFilterDropdown", leader_js)
        self.assertIn("leader-script-scroll", leader_js)


if __name__ == "__main__":
    unittest.main()
