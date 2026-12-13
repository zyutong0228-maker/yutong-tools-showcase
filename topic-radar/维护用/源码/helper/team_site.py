"""公司下载页里的团队选题页面与接口；不触及启动包和更新分发。"""

import json
import secrets
import tempfile
import time
import zipfile
from ipaddress import IPv6Address, ip_address, ip_network
from urllib.parse import parse_qs, urlsplit

import team
from http_files import SEND_CHUNK
from settings import TEAM_CSS_FILE, TEAM_LEADER_JS_FILE, TEAM_PAGE_FILE, TEAM_QRCODE_FILE


class TeamRequestMixin:
    @staticmethod
    def is_team_route(route):
        return route in ("/team", "/api/team") or route.startswith("/team/") or route.startswith("/api/team/")

    def _numeric_team_host(self, host):
        try:
            parts = urlsplit("//" + host)
            address = ip_address(parts.hostname or "")
            port = parts.port or (443 if self.server.company_origin.startswith("https:") else 80)
            return (address.is_private and not address.is_loopback and not address.is_link_local
                    and port == self.server.team_port and not parts.path and parts.username is None)
        except (ValueError, UnicodeError):
            return False

    def _same_ipv6_lan(self, client):
        if not isinstance(client, IPv6Address) or not client.is_global:
            return False
        try:
            local = ip_address(self.connection.getsockname()[0])
        except (OSError, ValueError):
            return False
        # 用这次连接实际到达的本机地址，通配监听地址 :: 不代表网段。
        return isinstance(local, IPv6Address) and client in ip_network((local, 64), strict=False)

    def _check_lan_and_host(self):
        client = ip_address(self.client_address[0])
        client = getattr(client, "ipv4_mapped", None) or client
        if not client.is_private and not self._same_ipv6_lan(client):
            self.json(403, {"error": "请从公司局域网访问。"})
            return False
        hosts = self.headers.get_all("Host")
        if hosts == [self.server.host_header]:
            return True
        if len(hosts) == 1 and self.is_team_route(self.route) and self._numeric_team_host(hosts[0]):
            return True
        message = "请用公司电脑给出的团队选题地址打开。" if self.is_team_route(self.route) else "请用公司 Mac 给出的网页地址打开。"
        self.json(403, {"error": message})
        return False

    def _team_session(self, role=None):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise team.TeamError(401, "请先选择身份。")
        return self.server.team_store.authenticate(token, role)

    def _team_token(self):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return token if scheme.lower() == "bearer" else ""

    def _team_body(self, limit=65536):
        if self.headers.get("Transfer-Encoding"):
            raise team.TeamError(400, "请求格式无效。")
        raw_length = self.headers.get("Content-Length", "")
        if not raw_length.isascii() or not raw_length.isdecimal() or not 0 < int(raw_length) <= limit:
            raise team.TeamError(400, "请求内容为空或过大。")
        if self.headers.get_content_type() != "application/json":
            raise team.TeamError(415, "请求格式无效。")
        try:
            data = json.loads(self.rfile.read(int(raw_length)).decode("utf-8"))
        except (ValueError, UnicodeError) as error:
            raise team.TeamError(400, "请求正文格式无效。") from error
        if not isinstance(data, dict):
            raise team.TeamError(400, "请求正文格式无效。")
        return data

    @staticmethod
    def _only_fields(body, allowed):
        if set(body) - set(allowed):
            raise team.TeamError(400, "请求含有不接受的字段。")

    def _team_download(self, record, video_path):
        submission_id = record["id"]
        filename = f"team-topic-{submission_id}.zip"
        with tempfile.TemporaryFile(dir=self.server.team_store.temp_dir) as output:
            with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
                archive.write(video_path, f"团队选题-{submission_id}.mp4")
                archive.writestr(f"团队选题-{submission_id}.txt", record.get("script") or "")
            size = output.tell()
            output.seek(0)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            if self.command == "HEAD":
                return
            while True:
                chunk = output.read(SEND_CHUNK)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _team_media(self):
        values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if set(values) != {"ticket"} or len(values["ticket"]) != 1:
            raise team.TeamError(400, "播放地址无效。")
        ticket = values["ticket"][0]
        with self.server.team_ticket_lock:
            item = self.server.team_media_tickets.get(ticket)
            if not item or item["expires"] <= time.monotonic():
                self.server.team_media_tickets.pop(ticket, None)
                item = None
        if not item:
            raise team.TeamError(401, "播放地址已失效，请重新打开。")
        session = {"role": item["role"], "name": item["name"], "colleagueId": item.get("colleagueId", "")}
        record, path = self.server.team_store.media_path(session, item["recordId"], item["kind"])
        if item["kind"] == "download":
            self._team_download(record, path)
        elif item["kind"] == "cover":
            mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
            self.reply(200, path.read_bytes(), mime)
        else:
            self.serve_media(path, "video")

    def handle_team_get(self):
        try:
            if self.route in ("/team", "/team/"):
                if not TEAM_PAGE_FILE.is_file():
                    raise team.TeamError(404, "团队选题页面还没装好。")
                self.reply(200, TEAM_PAGE_FILE.read_bytes(), "text/html; charset=utf-8")
                return
            if self.route == "/team/qrcodegen.js":
                if not TEAM_QRCODE_FILE.is_file():
                    raise team.TeamError(404, "二维码组件还没装好。")
                self.reply(200, TEAM_QRCODE_FILE.read_bytes(), "text/javascript; charset=utf-8")
                return
            if self.route == "/team/leader.js":
                if not TEAM_LEADER_JS_FILE.is_file():
                    raise team.TeamError(404, "团队选题页面还没装好。")
                self.reply(200, TEAM_LEADER_JS_FILE.read_bytes(), "text/javascript; charset=utf-8")
                return
            if self.route == "/team/team.css":
                if not TEAM_CSS_FILE.is_file():
                    raise team.TeamError(404, "团队选题样式还没装好。")
                self.reply(200, TEAM_CSS_FILE.read_bytes(), "text/css; charset=utf-8")
                return
            if self.route == "/api/team/config":
                self.json(200, self.server.team_store.config())
                return
            if self.route == "/api/team/media":
                self._team_media()
                return
            session = self._team_session()
            if self.route == "/api/team/records":
                values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                status = str((values.get("status") or [""])[0])
                person = str((values.get("person") or [""])[0])
                account = str((values.get("account") or [""])[0])
                raw_offset = str((values.get("offset") or ["0"])[0])
                raw_limit = str((values.get("limit") or ["0"])[0])
                offset = int(raw_offset) if raw_offset.isascii() and raw_offset.isdecimal() else 0
                limit = int(raw_limit) if raw_limit.isascii() and raw_limit.isdecimal() else 0
                result = self.server.team_store.list_records(session, status, person, account, offset=offset, limit=limit)
                result["identity"] = {"role": session["role"], "name": session["name"]}
                self.json(200, result)
                return
            if self.route == "/api/team/record":
                values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                record_id = str((values.get("id") or [""])[0])
                if not record_id:
                    raise team.TeamError(400, "缺少提交编号。")
                self.json(200, {"record": self.server.team_store.get_public_record(session, record_id)})
                return
            if self.route == "/api/team/mobile":
                if session["role"] != "leader":
                    raise team.TeamError(403, "只有领导能查看手机打开地址。")
                self.json(200, {"mobileUrl": team.mobile_team_url(self.server.company_origin)})
                return
            raise team.TeamError(404, "找不到团队选题接口。")
        except team.TeamError as error:
            self.json(error.status, {"error": str(error), "errorCode": error.code})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.json(500, {"error": "团队选题服务暂时出错，请联系维护的人。"})

    def _new_media_ticket(self, session, body):
        self._only_fields(body, ("id", "kind"))
        record_id = str(body.get("id") or "")
        kind = str(body.get("kind") or "video")
        if kind not in ("video", "cover", "download"):
            raise team.TeamError(400, "文件类型无效。")
        if kind == "download" and session["role"] != "leader":
            raise team.TeamError(403, "只有领导能存到自己电脑。")
        self.server.team_store.media_path(session, record_id, kind)
        ticket = secrets.token_urlsafe(32)
        with self.server.team_ticket_lock:
            now = time.monotonic()
            self.server.team_media_tickets = {
                key: value for key, value in self.server.team_media_tickets.items() if value["expires"] > now
            }
            self.server.team_media_tickets[ticket] = {
                "role": session["role"], "name": session["name"],
                "colleagueId": session.get("colleagueId", ""), "recordId": record_id,
                "kind": kind, "expires": now + 600,
            }
        return {"url": "/api/team/media?ticket=" + ticket, "expiresIn": 600}

    def handle_team_post(self):
        try:
            if self.route == "/api/team/session/colleague":
                body = self._team_body()
                self._only_fields(body, ("name", "accounts", "colleagueId", "resumeKey", "resumeToken"))
                self.json(200, self.server.team_store.colleague_session(
                    body.get("name"), body.get("accounts"),
                    colleague_id=body.get("colleagueId") or "",
                    resume_key=body.get("resumeKey") or "",
                    resume_token=body.get("resumeToken") or "",
                ))
                return
            if self.route == "/api/team/session/leader":
                body = self._team_body()
                self._only_fields(body, ("password", "confirmation"))
                self.json(200, self.server.team_store.leader_session(body.get("password"), body.get("confirmation")))
                return
            token = self._team_token()
            session = self._team_session()
            if self.route == "/api/team/session/resume-key":
                self.json(200, self.server.team_store.issue_resume_key(token))
                return
            if self.route == "/api/team/session/revoke":
                self.json(200, self.server.team_store.revoke(token))
                return
            if self.route == "/api/team/profile":
                body = self._team_body()
                self._only_fields(body, ("name", "accounts"))
                self.json(200, self.server.team_store.update_profile(token, body.get("name"), body.get("accounts")))
                return
            if self.route == "/api/team/check-works":
                body = self._team_body()
                self._only_fields(body, ("ids",))
                self.json(200, {"status": self.server.team_store.work_status(session, body.get("ids"))})
                return
            if self.route == "/api/team/submissions/prepare":
                body = self._team_body(limit=12 * 1024 * 1024)
                upload_id = self.server.team_store.prepare(session, body)
                self.json(200, {"uploadId": upload_id})
                return
            if self.route == "/api/team/submissions/video":
                values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(values) != {"uploadId"} or len(values["uploadId"]) != 1:
                    raise team.TeamError(400, "上传编号无效。")
                if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() not in ("video/mp4", "application/octet-stream"):
                    raise team.TeamError(415, "只接受 MP4 视频文件。")
                raw_length = self.headers.get("Content-Length", "")
                if (not raw_length.isascii() or not raw_length.isdecimal() or len(raw_length) > 10
                        or not 0 < int(raw_length) <= team.MAX_VIDEO_BYTES):
                    raise team.TeamError(413, "单个视频不能超过 1GB。")
                record = self.server.team_store.upload_video(session, values["uploadId"][0], self.rfile, int(raw_length))
                self.json(200, {"record": record})
                return
            if self.route == "/api/team/decision":
                body = self._team_body()
                self._only_fields(body, ("id", "decision", "reason"))
                record = self.server.team_store.decide(
                    session, body.get("id"), str(body.get("decision") or ""), str(body.get("reason") or ""),
                )
                self.json(200, {"record": record})
                return
            if self.route == "/api/team/media-ticket":
                body = self._team_body()
                self.json(200, self._new_media_ticket(session, body))
                return
            raise team.TeamError(404, "找不到团队选题接口。")
        except team.TeamError as error:
            self.json(error.status, {"error": str(error), "errorCode": error.code})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.json(500, {"error": "团队选题服务暂时出错，请联系维护的人。"})
