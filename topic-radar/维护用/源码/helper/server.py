#!/usr/bin/env python3
"""只监听本机地址，为本机工作台提供网页和操作。"""

import argparse
import json
import os
import re
import signal
import sys
import threading
import time
import traceback
import webbrowser
from http.server import ThreadingHTTPServer

import updater
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from http_files import FileHandler
from settings import GUIDE_HINT, GUIDE_ROUTE, LOOPBACK, config_script, load_config
from workbench import RequestError, Workbench, service
from wxc.util import _URL, UserError, now, sanitize_contacts, scrub

_ERROR_LOG_LOCK = threading.Lock()
_LOG_PASSCODE_RE = re.compile(
    r"(?P<quote>[\"']?)"
    r"(?P<cue>(?:一次性)?(?:配对|安全|领导|访问)?(?:口令|密码|密钥|令牌)|passcode)"
    r"(?P=quote)(?P<sep>\s*[:：=]\s*)"
    r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;，；。\"'}\]]+)",
    re.IGNORECASE,
)


def helper_log_path():
    """返回本机助手运行日志文件路径。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "视频号选题工作台" / "helper.log"
    if os.name == "nt":
        local_app = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / "AppData" / "Local"
        return local_app / "视频号选题工作台" / "Logs" / "helper.log"
    return Path.home() / ".local" / "state" / "视频号选题工作台" / "helper.log"


def _scrub_log_text(text):
    """脱敏完整错误文本：保留多行跨行匹配与超长诊断内容，遮蔽网址、中文口令、密钥和联系方式。"""
    value = _URL.sub("[网址已隐藏]", str(text or ""))
    value = _LOG_PASSCODE_RE.sub(r"\g<quote>\g<cue>\g<quote>\g<sep>[已隐藏]", value)
    return sanitize_contacts(value)


def record_unexpected_error(method, route, error):
    """将未捕获异常的接口名和脱敏后的完整 traceback 追加写入 helper.log。"""
    try:
        tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        entry = f"[{now().isoformat()}] {method} {_scrub_log_text(route)} -> {type(error).__name__}\n{_scrub_log_text(tb)}\n\n"
        log_path = helper_log_path()
        with _ERROR_LOG_LOCK:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as stream:
                stream.write(entry)
    except OSError:
        pass

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
API_METHODS = {
    "/api/ready": "GET",
    "/api/status": "GET",
    "/api/version-check": "GET",
    "/api/update/start": "POST",
    "/api/update/progress": "POST",
    "/api/pair/request": "POST",
    "/api/pair": "POST",
    "/api/revoke": "POST",
    "/api/setup/start": "POST",
    "/api/setup/progress": "POST",
    "/api/setup/dismiss": "POST",
    "/api/search/consent": "POST",
    "/api/search/start": "POST",
    "/api/search/progress": "POST",
    "/api/search/restart-wechat": "POST",
    "/api/search/clear-wechat-cache": "POST",
    "/api/search/cancel": "POST",
    "/api/search/download-decision": "POST",
    "/api/links/consent": "POST",
    "/api/links/start": "POST",
    "/api/links/progress": "POST",
    "/api/links/cancel": "POST",
    "/api/export": "POST",
    "/api/material-dir": "POST",
    "/api/material-dir/choose": "POST",
    "/api/material-space": "GET",
    "/api/ai-key": "GET",
    "/api/ai-key/save": "POST",
    "/api/tasks": "GET",
    "/api/tasks/plan": "POST",
    "/api/tasks/start": "POST",
    "/api/tasks/retry": "POST",
    "/api/tasks/repolish": "POST",
    "/api/tasks/cancel": "POST",
    "/api/tasks/dismiss": "POST",
    "/api/tasks/pause": "POST",
    "/api/tasks/resume": "POST",
    "/api/asr/repair/start": "POST",
    "/api/asr/repair/progress": "POST",
    "/api/asr/repair/cancel": "POST",
    "/api/scripts/export": "POST",
    "/api/team/config": "GET",
    "/api/team/names": "GET",
    "/api/team/identity/colleague": "POST",
    "/api/team/profile": "POST",
    "/api/team/identity/leader": "POST",
    "/api/team/identity/clear": "POST",
    "/api/team/preselection": "GET",
    "/api/team/preselection/add": "POST",
    "/api/team/preselection/update": "POST",
    "/api/team/preselection/remove": "POST",
    "/api/team/uploads/begin": "POST",
    "/api/team/submissions": "GET",
    "/api/team/submissions/script": "POST",
    "/api/files/open": "POST",
    "/api/files/read": "POST",
    "/api/media/ticket": "POST",
    "/api/media/stream": "GET",
    "/api/pool": "GET",
    "/api/pool/add": "POST",
    "/api/pool/remove": "POST",
    "/api/pool/note": "POST",
    "/api/blocklist": "GET",
    "/api/blocklist/add": "POST",
    "/api/blocklist/remove": "POST",
    "/api/pool/search-accounts/consent": "POST",
    "/api/pool/search-accounts/start": "POST",
    "/api/pool/search-accounts/progress": "POST",
    "/api/pool/search-accounts/cancel": "POST",
    "/api/pool/refresh/consent": "POST",
    "/api/pool/refresh/start": "POST",
    "/api/pool/refresh/progress": "POST",
    "/api/pool/refresh/cancel": "POST",
}
MAX_BODY = 96 * 1024


def ready_response(server):
    if time.monotonic() < getattr(server, "update_ready_grace_until", 0):
        raise RequestError(503, "助手正在完成更新重启，请稍等。")
    return {"running": True}


class Handler(FileHandler):
    def request_origin(self):
        values = self.headers.get_all("Origin", [])
        if values == [self.server.local_address]:
            return values[0]
        # 同地址 GET 在 Chrome 不带 Origin。只接受浏览器明确标为同源的请求。
        if (not values and self.command == "GET"
                and self.headers.get("Sec-Fetch-Site") == "same-origin"):
            return self.server.local_address
        raise RequestError(403, "请用启动助手后打开的本机工作台操作。")

    def body(self):
        length = self.headers.get("Content-Length", "")
        if (self.headers.get("Transfer-Encoding") or not length.isascii() or not length.isdecimal()
                or len(length) > 6 or not 0 < int(length) <= MAX_BODY):
            raise RequestError(400, "请求大小无效。")
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请求格式无效。")
        try:
            data = json.loads(self.rfile.read(int(length)))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, UnicodeError) as error:
            raise RequestError(400, "请求格式无效。") from error
        return data

    def api_response(self, origin):
        route = self.route
        if API_METHODS.get(route) != self.command:
            raise RequestError(404, "找不到这个操作。")
        if self.headers.get("X-WXC-Workbench") != "1":
            raise RequestError(403, "请从工作台网页操作。")
        app = self.server.app
        body = self.body() if self.command == "POST" else {}
        if route == "/api/ready":
            return ready_response(self.server)
        if route == "/api/pair/request":
            return app.request_pair(origin)
        if route == "/api/pair":
            return app.pair(origin, body.get("code"))
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            token = ""
        owner = app.authenticate(origin, token)
        if route == "/api/status":
            return app.status(owner)
        if route == "/api/version-check":
            return app.version_info()
        if route == "/api/update/start":
            return app.start_update(owner, body)
        if route == "/api/update/progress":
            return app.update_progress(owner, body.get("id"))
        if route == "/api/revoke":
            return app.revoke(owner)
        if route == "/api/setup/start":
            return app.start_setup(owner, body)
        if route in ("/api/setup/progress", "/api/setup/dismiss"):
            return app.setup_status(owner, body, dismiss=route.endswith("/dismiss"))
        if route == "/api/search/consent":
            return app.offer_consent(owner, body)
        if route == "/api/search/start":
            return app.start_search(owner, body)
        if route == "/api/search/restart-wechat":
            return app.restart_wechat(owner, body)
        if route == "/api/search/clear-wechat-cache":
            return app.clear_wechat_cache(owner, body)
        if route == "/api/search/download-decision":
            return app.decide_auto_download(owner, body)
        if route == "/api/links/consent":
            return app.offer_link_parse(owner, body)
        if route == "/api/links/start":
            return app.start_link_parse(owner, body)
        if route == "/api/export":
            return app.export(owner, body)
        if route == "/api/material-dir":
            return app.set_material_dir(body.get("path"))
        if route == "/api/material-dir/choose":
            return app.choose_material_dir()
        if route == "/api/material-space":
            return app.material_space()
        if route == "/api/ai-key":
            return app.ai_key_status()
        if route == "/api/ai-key/save":
            return app.set_personal_ai_key(body)
        if route == "/api/tasks":
            return app.list_tasks(owner)
        if route == "/api/tasks/plan":
            return app.plan_tasks(owner, body)
        if route == "/api/tasks/start":
            return app.start_tasks(owner, body)
        if route == "/api/tasks/retry":
            return app.retry_task(owner, body)
        if route == "/api/tasks/repolish":
            return app.repolish_task(owner, body)
        if route == "/api/tasks/cancel":
            return app.cancel_tasks(owner, body)
        if route == "/api/tasks/dismiss":
            return app.dismiss_tasks(owner, body)
        if route == "/api/tasks/pause":
            return app.pause_all_tasks(owner)
        if route == "/api/tasks/resume":
            return app.resume_all_tasks(owner, body)
        if route == "/api/asr/repair/start":
            return app.start_asr_repair(owner, body)
        if route in ("/api/asr/repair/progress", "/api/asr/repair/cancel"):
            job = app.asr_repair_job(owner, body.get("id"))
            if route.endswith("/cancel"):
                job.cancelled.set()
            return job.snapshot()
        if route == "/api/scripts/export":
            return app.export_scripts(owner, body)
        if route == "/api/team/config":
            return app.team_config(owner)
        if route == "/api/team/names":
            return app.team_names(owner)
        if route == "/api/team/identity/colleague":
            return app.team_choose_colleague(owner, body)
        if route == "/api/team/profile":
            return app.team_update_profile(owner, body)
        if route == "/api/team/identity/leader":
            return app.team_choose_leader(owner)
        if route == "/api/team/identity/clear":
            return app.team_clear_identity(owner)
        if route == "/api/team/preselection":
            return app.team_preselection(owner)
        if route == "/api/team/preselection/add":
            return app.team_add_preselection(owner, body)
        if route == "/api/team/preselection/update":
            return app.team_update_preselection(owner, body)
        if route == "/api/team/preselection/remove":
            return app.team_remove_preselection(owner, body)
        if route == "/api/team/uploads/begin":
            return app.team_begin_uploads(owner, body)
        if route == "/api/team/submissions":
            return app.team_submissions(owner)
        if route == "/api/team/submissions/script":
            return app.team_submission_script(owner, body)
        if route == "/api/files/open":
            return app.open_file(owner, body)
        if route == "/api/files/read":
            return app.read_file(owner, body)
        if route == "/api/media/ticket":
            return app.create_media_ticket(owner, body)
        if route == "/api/pool":
            return app.list_pool()
        if route == "/api/pool/add":
            return app.add_pool_blogger(body)
        if route == "/api/pool/remove":
            return app.remove_pool_blogger(body)
        if route == "/api/pool/note":
            return app.update_pool_note(body)
        if route == "/api/blocklist":
            return app.list_blocklist()
        if route == "/api/blocklist/add":
            return app.add_blocked_account(body)
        if route == "/api/blocklist/remove":
            return app.remove_blocked_account(body)
        if route == "/api/pool/search-accounts/consent":
            return app.offer_account_search(owner, body)
        if route == "/api/pool/search-accounts/start":
            return app.start_account_search(owner, body)
        if route in ("/api/pool/search-accounts/progress", "/api/pool/search-accounts/cancel"):
            job = app.account_job(owner, body.get("id"))
            if route.endswith("/cancel"):
                job.cancelled.set()
            return job.snapshot()
        if route == "/api/pool/refresh/consent":
            return app.offer_pool_refresh(owner, body)
        if route == "/api/pool/refresh/start":
            return app.start_pool_refresh(owner, body)
        job = app.job(owner, body.get("id"))
        if route in ("/api/search/cancel", "/api/pool/refresh/cancel", "/api/links/cancel"):
            job.cancelled.set()
            if job.done.is_set() and getattr(job, "auto_download_decision", "") != "yes":
                app.decide_auto_download(owner, {"id": job.id, "download": False, "reason": "cancel"})
        return job.snapshot()

    def handle_request(self):
        try:
            if self.headers.get_all("Host") != [self.server.host_header]:
                raise RequestError(403, "本机助手地址无效。")
            if not self.route.startswith("/api/"):
                if self.command not in ("GET", "HEAD"):
                    raise RequestError(404, "找不到这个操作。")
                if self.route == "/workbench-config.js":
                    self.reply(200, config_script(helper=self.server.local_address),
                               "text/javascript; charset=utf-8")
                elif self.route == GUIDE_ROUTE:
                    self.serve_guide()
                else:
                    self.serve_asset()
                return

            origin = self.request_origin()
            if self.route == "/api/pool/avatar" and self.command == "GET":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(query) != {"key", "sig"} or any(len(values) != 1 for values in query.values()):
                    raise RequestError(404, "找不到头像。")
                data, mime = self.server.app.avatars.read(query["key"][0], query["sig"][0])
                self.reply(200, data, mime)
                return
            if self.route == "/api/media/stream":
                if self.command not in ("GET", "HEAD"):
                    raise RequestError(404, "找不到这个操作。")
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(query) != {"ticket"} or len(query["ticket"]) != 1:
                    raise RequestError(400, "播放地址无效。")
                path, kind = self.server.app.resolve_media_ticket(query["ticket"][0])
                self.serve_media(path, kind)
                return
            result = self.api_response(origin)
            if isinstance(result, tuple) and len(result) == 3 and isinstance(result[2], bytes):
                filename, mime_type, data_bytes = result
                ascii_fallback = "export" + Path(filename).suffix
                disposition = f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"
                self.reply(200, data_bytes, mime_type, {"Content-Disposition": disposition})
            elif isinstance(result, bytes):
                self.reply(200, result, XLSX, {"Content-Disposition": 'attachment; filename="radar.xlsx"'})
            else:
                self.json(200, result)
                if (self.route in ("/api/update/start", "/api/update/progress")
                        and isinstance(result, dict) and result.get("restartRequired")
                        and self.server.app.mark_update_restart()):
                    threading.Thread(target=_delayed_shutdown, args=(self.server,), daemon=True).start()
        except RequestError as error:
            self.json(error.status, {"error": str(error)})
        except UserError as error:
            self.json(400, {"error": scrub(error)})
        except (TimeoutError, ConnectionError):
            return
        except Exception as error:
            record_unexpected_error(self.command, self.route, error)
            self.json(500, {"error": f"本机助手出错（{type(error).__name__}）。{GUIDE_HINT}"})

    do_GET = do_HEAD = do_POST = do_OPTIONS = handle_request


def create_server(app, port):
    server = ThreadingHTTPServer((LOOPBACK, port), Handler)
    server.host_header = f"{LOOPBACK}:{server.server_port}"
    server.local_address = "http://" + server.host_header
    server.app = app
    try:
        update_status = updater.read_status(app.package_root)
        updated_at = float(update_status.get("time") or 0)
    except (updater.UpdateError, TypeError, ValueError, OSError):
        update_status, updated_at = {}, 0
    recently_updated = update_status.get("status") == "updated" and 0 <= time.time() - updated_at <= 30
    server.update_ready_grace_until = time.monotonic() + 3 if recently_updated else 0
    return server


def stop_serving(_signal, _frame):
    raise KeyboardInterrupt


def _delayed_shutdown(server):
    time.sleep(0.4)
    server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="启动后打开本机工作台")
    parser.add_argument("--check-env", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check_env:
        env = service.check(offline=True)
        env["专用证书私钥存在"] = service.cert_paths()[1].is_file()
        env["采集代理端口开启"] = service.port_open(service.PROXY_PORT)
        print(json.dumps(env, ensure_ascii=False))
        return

    config = load_config()
    import workbench as workbench_module
    workbench_module.AUTO_FIX_AFTER_MANUAL_QUIT = True  # 用户自己按 ⌘Q 退出微信时，自动清缓存并重开
    app = Workbench(
        Path.home() / ".wxc-workbench",
        asset_base_url=config.get("asset_base_url", ""),
        package_version=config.get("package_version", ""),
    )
    with create_server(app, config["helper_port"]) as server:
        signal.signal(signal.SIGTERM, stop_serving)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, stop_serving)
        print(f"本机助手已启动。浏览器打开 {server.local_address}", flush=True)
        print("请保持本窗口开着。结束时按 Ctrl+C，等待恢复完成。", flush=True)
        try:
            if args.open:
                webbrowser.open(server.local_address)
            server.serve_forever()
        except KeyboardInterrupt:
            print("正在收尾，请等当前操作结束。", flush=True)
        finally:
            app.close()
        return updater.RESTART_EXIT_CODE if app.update_restart_requested else 0


if __name__ == "__main__":
    raise SystemExit(main())
