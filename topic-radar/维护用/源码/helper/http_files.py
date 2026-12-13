"""网页服务和本机助手共用的静态文件响应。"""

import json
import os
from http.server import BaseHTTPRequestHandler
from urllib.parse import quote, unquote, urlsplit

from settings import ASSETS, GUIDE_FILE, file_type

SEND_CHUNK = 256 * 1024


class FileHandler(BaseHTTPRequestHandler):
    def setup(self):
        # 连续 30 秒一点数据都传不动才断开，避免卡死的连接一直占着公司 Mac。
        self.request.settimeout(30)
        super().setup()

    def log_message(self, *_args):
        # 不记查询词、口令、凭据、作品和本机路径。
        pass

    @property
    def route(self):
        return unquote(urlsplit(self.path).path)

    def reply(self, status, body=b"", mime="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            # 连接超时是每次发送的总时长，启动包两百多 MB 一次发完会在 10 秒处被掐断；分块发送，每块各自计时。
            view = memoryview(body)
            for start in range(0, len(view), SEND_CHUNK):
                self.wfile.write(view[start:start + SEND_CHUNK])

    def json(self, status, data, headers=None):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode(), headers=headers)

    def serve_media(self, path, kind):
        try:
            handle = path.open("rb")
        except OSError:
            self.json(404, {"error": "找不到要打开的文件。"})
            return
        with handle:
            size = os.fstat(handle.fileno()).st_size
            range_header = self.headers.get("Range", "")
            start, end, status = 0, size - 1, 200
            if range_header:
                valid = range_header.startswith("bytes=") and "," not in range_header
                first, separator, last = range_header[6:].partition("-") if valid else ("", "", "")
                if first:
                    valid = first.isdecimal() and (not last or last.isdecimal())
                    start = int(first) if valid else 0
                    end = int(last) if valid and last else size - 1
                elif separator and last.isdecimal() and int(last) > 0:
                    length = min(int(last), size)
                    start, end = size - length, size - 1
                else:
                    valid = False
                end = min(end, size - 1)
                if not valid or not separator or start >= size or start < 0 or end < start:
                    self.json(416, {"error": "播放范围无效。"}, {"Content-Range": f"bytes */{size}"})
                    return
                status = 206
            length = max(0, end - start + 1)
            headers = {
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
            }
            if status == 206:
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            self.send_response(status)
            self.send_header("Content-Type", "image/jpeg" if kind == "frame" else "video/mp4")
            self.send_header("Content-Length", str(length))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command == "HEAD" or not length:
                return
            handle.seek(start)
            remaining = length
            try:
                while remaining:
                    chunk = handle.read(min(SEND_CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return

    def serve_asset(self):
        path = ASSETS.get(self.route)
        if path and path.is_file():
            self.reply(200, path.read_bytes(), file_type(path))
        else:
            self.json(404, {"error": "找不到这个页面。"})

    def serve_guide(self):
        if not GUIDE_FILE.is_file():
            self.json(404, {"error": "找不到排查手册。"})
            return
        self.reply(200, GUIDE_FILE.read_bytes(), "text/markdown; charset=utf-8", {
            "Content-Disposition": f"attachment; filename=workbench-guide.md; filename*=UTF-8''{quote(GUIDE_FILE.name)}",
        })
