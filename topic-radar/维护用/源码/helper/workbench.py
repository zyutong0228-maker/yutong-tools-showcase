"""本机配对、环境检查、同进程工具配置（带进度）、首次接通重开微信与搜索结果。"""

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import updater
from settings import (COMMON, FFMPEG_ASSETS, GUIDE_HINT, HERE, PLATFORM_ASR_WHEELS, ROOT,
                      display_version as normalize_display_version, latest_release, load_config)

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

import account_lock  # noqa: E402
import doc_export  # noqa: E402
import polish  # noqa: E402
import storage  # noqa: E402
import tasks  # noqa: E402
import team  # noqa: E402
from wxc import excel, manifest, radar, service, setup_tools  # noqa: E402
from wxc.system_command import run_command, windows_process_options  # noqa: E402
from wxc.api import Api  # noqa: E402
from wxc.util import (PageDisconnected, StructuredUserError, UserError, atomic_write_json, read_json,  # noqa: E402
                      resolve_range, scrub)

LEASE_SECONDS = 120 if sys.platform == "win32" else 18
DOWNLOAD_LEASE_SECONDS = 120 if sys.platform == "win32" else 18
SEARCH_PAGE_TIMEOUT = "等待网页响应超时，请保持工作台页面开着。"
SEARCH_SECONDS = 240
FIRST_WECHAT_WAIT_SECONDS = 180
REPEAT_WECHAT_WAIT_SECONDS = 180
# 视频号页面刚连上时，页面里的搜索入口可能还没准备好；这段时间内的“暂不可用”只重查不报错
PROBE_WARMUP_SECONDS = 15
SEARCH_API_TIMEOUT_SECONDS = 20
WECHAT_QUIT_TIMEOUT_SECONDS = 20
WECHAT_RESTART_SETTLE_SECONDS = 5
AUTO_DOWNLOAD_ESTIMATE_BYTES = 25_000_000
AUTO_DOWNLOAD_CONFIRM_SECONDS = 180
MEDIA_TICKET_SECONDS = 600
AVATAR_MAX_BYTES = 512 * 1024
AVATAR_TYPES = {
    "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
}

SETUP_LABELS = {
    "downloader": "视频号下载器",
    "ffmpeg": "视频检查工具",
    "excel": "Excel 组件",
    "certificate": "本机通行证",
    "script": "关键词搜索组件",
    "script-update": "关键词搜索组件",
}


class RequestError(UserError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _avatar_type(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return ""


def _avatar_source(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme not in ("http", "https")
            or not (host in ("qlogo.cn", "qpic.cn") or host.endswith((".qlogo.cn", ".qpic.cn")))
            or parts.netloc.lower() != host):
        return ""
    return parts._replace(scheme="https", fragment="").geturl()


class _AvatarRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        source = _avatar_source(newurl)
        if not source:
            raise ValueError("无效的头像来源")
        return super().redirect_request(req, fp, code, msg, headers, source)


class AvatarCache:
    """按账号保存小图。池文件与搜索结果都只引用本机图片。"""

    def __init__(self, state_dir):
        self.folder = state_dir / "blogger-avatars"
        self.secret = secrets.token_bytes(32)

    def _path(self, key):
        return self.folder / key

    def _signature(self, key):
        return hmac.digest(self.secret, key.encode("ascii"), "sha256").hex()

    def url(self, username):
        key = hashlib.sha256(username.encode("utf-8")).hexdigest()
        path = self._path(key)
        if not self.folder.is_symlink() and not path.is_symlink() and path.is_file():
            return f"/api/pool/avatar?key={key}&sig={self._signature(key)}"
        return ""

    def read(self, key, signature):
        if (not re.fullmatch(r"[0-9a-f]{64}", key)
                or not re.fullmatch(r"[0-9a-f]{64}", signature)
                or not hmac.compare_digest(signature, self._signature(key))):
            raise RequestError(404, "找不到头像。")
        path = self._path(key)
        if self.folder.is_symlink() or path.is_symlink() or not path.is_file():
            raise RequestError(404, "找不到头像。")
        with path.open("rb") as handle:
            data = handle.read(AVATAR_MAX_BYTES + 1)
        image_type = _avatar_type(data)
        if not image_type or len(data) > AVATAR_MAX_BYTES:
            raise RequestError(404, "找不到头像。")
        return data, AVATAR_TYPES[image_type]

    def _save(self, username, url, timeout):
        try:
            source = _avatar_source(url)
            if not source or self.folder.is_symlink():
                return
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _AvatarRedirect())
            request = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"})
            with opener.open(request, timeout=timeout) as response:
                data = response.read(AVATAR_MAX_BYTES + 1)
            if len(data) > AVATAR_MAX_BYTES or not _avatar_type(data):
                return
            key = hashlib.sha256(username.encode("utf-8")).hexdigest()
            target = self._path(key)
            self.folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as handle:
                temporary = Path(handle.name)
                try:
                    handle.write(data)
                    handle.close()
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
        except (OSError, ValueError):
            # 头像是可选项，下载失败时照常交付搜索结果。
            return

    def capture(self, accounts, cancelled):
        deadline = time.monotonic() + 5

        def save(account):
            remaining = deadline - time.monotonic()
            if remaining > 0 and not cancelled.is_set():
                self._save(account["username"], account["headUrl"], min(remaining, 2.5))

        missing = [account for account in accounts
                   if account.get("headUrl") and not self.url(account["username"])]
        if missing and not cancelled.is_set():
            with ThreadPoolExecutor(max_workers=min(8, len(missing))) as executor:
                list(executor.map(save, missing))


def local_confirmation(origin, code):
    windows = sys.platform == "win32"
    if windows:
        # 在可超时退出的独立进程里显示 Windows 系统确认框，默认选择取消。
        script = (
            "import ctypes, sys; "
            "result = ctypes.windll.user32.MessageBoxW(None, sys.argv[1], sys.argv[2], 0x10124); "
            "sys.exit(0 if result == 6 else 1)"
        )
        message = f"配对网页：{origin}\n一次性口令：{code}\n同意后，在你刚打开的工作台输入上面的口令。"
        command = [sys.executable, "-c", script, message, "视频号选题工作台"]
    else:
        # 通过参数传地址和口令，避免把它们拼成 AppleScript。
        script = """
on run argv
    display dialog ("配对网页：" & item 1 of argv & return & "一次性口令：" & item 2 of argv & return & "同意后，在你刚打开的工作台输入上面的口令。") with title "视频号选题工作台" buttons {"取消", "同意配对"} default button "同意配对" cancel button "取消" giving up after 60
    return button returned of result
end run
"""
        command = ["/usr/bin/osascript", "-e", script, origin, code]
    try:
        result = run_command(command, stdin=subprocess.DEVNULL, capture_output=True, text=not windows, timeout=65)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and (windows or result.stdout.strip() == "同意配对")


def pick_material_directory(initial_dir=""):
    """弹出系统原生选文件夹窗口，取消时返回 None。"""
    if sys.platform == "darwin":
        start = Path(initial_dir).expanduser() if initial_dir else None
        if start and start.is_dir():
            script = (
                "on run argv\n"
                "    try\n"
                '        set chosen to choose folder with prompt "请选择素材保存目录" default location POSIX file (item 1 of argv)\n'
                "        return POSIX path of chosen\n"
                "    on error number -128\n"
                '        return ""\n'
                "    end try\n"
                "end run"
            )
            cmd = ["/usr/bin/osascript", "-e", script, str(start)]
        else:
            script = (
                "try\n"
                '    set chosen to choose folder with prompt "请选择素材保存目录"\n'
                "    return POSIX path of chosen\n"
                "on error number -128\n"
                '    return ""\n'
                "end try"
            )
            cmd = ["/usr/bin/osascript", "-e", script]
        try:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise UserError("无法弹出系统选文件夹窗口。") from err
        if res.returncode != 0:
            raise UserError("无法弹出系统选文件夹窗口。")
        chosen = (res.stdout or "").strip()
        return chosen or None

    if sys.platform == "win32":
        start = str(Path(initial_dir).expanduser()) if initial_dir else ""
        tk_script = (
            "import sys, tkinter as tk; from tkinter import filedialog; "
            "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
            "p = filedialog.askdirectory(title='请选择素材保存目录', initialdir=sys.argv[1] or None); "
            "root.destroy(); print(p or '')"
        )
        try:
            res = run_command([sys.executable, "-c", tk_script, start], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
            if res.returncode == 0:
                chosen = (res.stdout or "").strip()
                return chosen or None
        except (OSError, subprocess.TimeoutExpired):
            pass
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$d.Description = '请选择素材保存目录'; "
            "if ($env:WXC_INIT_DIR -and (Test-Path $env:WXC_INIT_DIR)) { $d.SelectedPath = $env:WXC_INIT_DIR }; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
        )
        try:
            env = {**os.environ, "WXC_INIT_DIR": start}
            res = run_command(["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180, env=env)
            if res.returncode == 0:
                chosen = (res.stdout or "").strip()
                return chosen or None
        except (OSError, subprocess.TimeoutExpired) as err:
            raise UserError("无法弹出系统选文件夹窗口。") from err
        raise UserError("无法弹出系统选文件夹窗口。")

    raise UserError("当前系统暂不支持弹出选文件夹窗口。")


def hashed(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _iso_after(later, earlier):
    if not later or not earlier:
        return False
    try:
        return datetime.fromisoformat(str(later)) > datetime.fromisoformat(str(earlier))
    except ValueError:
        return False


def _is_newer_version(latest, current):
    """比较启动包版本号：按数字段依次比较，无法解析时回退为字符串不等。"""
    latest_str = str(latest or "").strip()
    current_str = str(current or "").strip()
    if not latest_str or not current_str or latest_str == current_str:
        return False
    latest_nums = [int(x) for x in re.findall(r"\d+", latest_str)]
    current_nums = [int(x) for x in re.findall(r"\d+", current_str)]
    if latest_nums and current_nums and latest_nums != current_nums:
        return latest_nums > current_nums
    return latest_str != current_str


def _default_version_fetcher(url, timeout=1.5):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": "wxc-workbench-helper"})
    manifest_request = parts.path == "/api/update/manifest"
    response = updater.open_update_url(req, timeout=timeout)
    limit = updater.MAX_MANIFEST_BYTES if manifest_request else 8192
    with response as resp:
        raw = resp.read(limit + 1)
    if len(raw) > limit:
        return None
    data = json.loads(raw)
    return data if isinstance(data, dict) else None


_PENDING_BACKUP_NOTICE = "发现尚待恢复的上网设置。搜索前会先检查原备份。"


ENV_CHECK_TIMEOUT = 10


def check_environment():
    reports = {}
    commands = {
        "本机工具": [str(COMMON / "wxc.py"), "tools", "check"],
        "搜索环境": [str(HERE / "server.py"), "--check-env"],
    }
    for stage, command in commands.items():
        try:
            # 电脑忙时单项检查要好几秒（11-28 实测负载高时搜索环境检查 6.5 秒），等待放宽到 10 秒。
            run = run_command([sys.executable, *command], stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=ENV_CHECK_TIMEOUT, check=True,
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            reports[stage] = json.loads(run.stdout)
        except subprocess.TimeoutExpired:
            print(f"{stage}检查超过 {ENV_CHECK_TIMEOUT} 秒", flush=True)
            return {"ready": False, "error": f"{stage}检查超时，请重试。"}
        except (OSError, ValueError, subprocess.CalledProcessError) as err:
            detail = getattr(err, "stderr", b"") or b""
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", "replace")
            print(f"{stage}检查失败：{type(err).__name__} {scrub(detail.strip()[-300:])}", flush=True)
            return {"ready": False, "error": f"{stage}检查失败。"}

    tools, env = reports.values()
    missing = []
    blocked = []
    if not tools["downloader"]["找到"]:
        missing.append("downloader")
    elif not tools["downloader"].get("可执行") or env["下载器"]["匹配"] is False:
        blocked.append("已有的视频号下载器无法在这台电脑上运行。")
    if not (tools.get("ffmpeg") or {}).get("找到"):
        missing.append("ffmpeg")
    elif tools["ffmpeg"].get("可执行") is False:
        blocked.append("已有的视频检查工具无法在这台电脑上运行。")
    if not env["Excel组件"]:
        missing.append("excel")
    if not (env["专用证书已生成"] and env["专用证书已信任"] and env["专用证书私钥存在"]):
        already_generated = env["专用证书已生成"] and env["专用证书私钥存在"]
        if not already_generated and env.get("可生成专用证书", env.get("openssl")) is False:
            blocked.append("这台电脑缺少生成本机通行证的组件，请重新下载完整启动包。")
        else:
            missing.append("certificate")
    script = env["关键词搜索脚本"]["状态"]
    if script == "未安装":
        missing.append("script")
    elif script == "需更新":
        missing.append("script-update")
    elif script == "存在非本工具脚本":
        blocked.append("这台电脑已有别处安装的关键词搜索脚本，工作台保留了原文件。")
    elif script != "已安装":
        blocked.append("这台电脑上的关键词搜索组件暂时读不到。")
    if "当前已指向采集代理" not in env:
        return {"ready": False, "error": "无法读取这台电脑的上网设置。"}
    notices = []
    if env["上网设置备份"] == "待恢复":
        notices.append(_PENDING_BACKUP_NOTICE)
    if env["当前已指向采集代理"] and not env.get("采集代理端口开启"):
        notices.append("发现上网设置仍指向已退出的采集代理（127.0.0.1:2023），请先检查系统网络代理设置。")
    return {
        "ready": not (missing or blocked), "missing": missing,
        **({"blocked": blocked} if blocked else {}),
        "notice": " ".join(notices),
    }


def run_install_part(part, *, asset_base_url="", on_progress=None, cancel=None):
    """在已持有 runtime_lock 的同一进程内执行单步安装，避免子进程自锁并支持流式进度。"""
    if part == "downloader":
        return setup_tools.install_downloader(
            asset_base_url=asset_base_url, on_progress=on_progress, cancel=cancel,
        )
    if part == "excel":
        return setup_tools.install_excel(on_progress=on_progress, cancel=cancel)
    if part == "ffmpeg":
        return setup_tools.install_ffmpeg_from_wheel(
            asset_base_url=asset_base_url, ffmpeg_assets=FFMPEG_ASSETS,
            on_progress=on_progress, cancel=cancel, force=True,
        )
    if part == "certificate":
        if on_progress:
            on_progress({"phase": "installing", "detail": "如未看到系统密码框，请按 ⌘Tab 切换寻找并输入开机密码。"})
        return service.install_certificate()
    if part in ("script", "script-update"):
        if on_progress:
            on_progress({"phase": "installing", "detail": "正在写入关键词搜索组件…"})
        return radar.install_script()
    raise UserError(f"不认识的安装项目：{part}")


def _human_size(num_bytes):
    if num_bytes < 1024 * 1024:
        return f"{max(1, num_bytes // 1024)} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class Setup:
    def __init__(self, parts, *, asset_base_url="", on_script_changed=None):
        self.id = secrets.token_urlsafe(24)
        self.parts = tuple(parts)
        self.asset_base_url = asset_base_url
        self.on_script_changed = on_script_changed
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self.stage = "准备安装"
        self.errors = []
        self.report = None
        self.changed = False
        self.current_index = 0
        self.items = [
            {
                "key": part,
                "label": SETUP_LABELS.get(part, part),
                "status": "waiting",
                "percent": 0,
                "detail": "等待处理",
                "error": "",
            }
            for part in self.parts
        ]

    def _update_item(self, index, **fields):
        with self._lock:
            self.items[index].update(fields)

    def snapshot(self):
        with self._lock:
            done = self.done.is_set()
            result = {
                "id": self.id,
                "stage": self.stage,
                "done": done,
                "currentIndex": self.current_index,
                "total": len(self.items),
                "items": [dict(item) for item in self.items],
            }
            if done:
                result.update(report=self.report, errors=self.errors[:], changed=self.changed)
            return result

    def run(self):
        try:
            with service.runtime_lock():
                with self._lock:
                    self.stage = "复查已安装的工具"
                before = check_environment()
                if before.get("error"):
                    with self._lock:
                        self.report = before
                    return
                still_missing = set(before.get("missing") or ())
                for idx, part in enumerate(self.parts):
                    if self.cancelled.is_set():
                        break
                    with self._lock:
                        self.current_index = idx + 1
                    if part not in still_missing:
                        self._update_item(idx, status="done", percent=100, detail="已有，跳过")
                        continue
                    self._install_one(idx, part)

                if not self.cancelled.is_set():
                    with self._lock:
                        self.stage = "重新检查安装结果"
                    report = check_environment()
                    self._sync_recheck_report(report)
                    with self._lock:
                        self.report = report
        except UserError as error:
            msg = scrub(error)
            with self._lock:
                self.errors.append(msg)
        except Exception as error:
            msg = f"安装过程中出错（{type(error).__name__}）。{GUIDE_HINT}"
            with self._lock:
                self.errors.append(msg)
        finally:
            self.done.set()

    def _sync_recheck_report(self, report):
        if not isinstance(report, dict):
            return
        if report.get("error"):
            with self._lock:
                if report["error"] not in self.errors:
                    self.errors.append(str(report["error"]))
            return
        after_missing = set(report.get("missing") or ())
        after_blocked = list(report.get("blocked") or ())
        block_hints = {
            "downloader": ("下载器",),
            "certificate": ("通行证", "证书"),
            "script": ("搜索脚本", "关键词搜索组件"),
            "script-update": ("搜索脚本", "关键词搜索组件"),
        }
        for idx, item in enumerate(self.items):
            if item["status"] != "done":
                continue
            key = item["key"]
            label = item["label"]
            if key in after_missing:
                if key == "certificate":
                    reason = "安装命令已结束，但复查发现本机通行证仍未被系统信任，请点「重试」并在密码框里完成确认。"
                else:
                    reason = f"安装后复查仍缺少{label}，请点「重试」或查看排查手册。"
                self._update_item(idx, status="failed", percent=0, detail=reason, error=reason)
                with self._lock:
                    self.errors.append(f"{label}：{reason}")
                continue
            markers = block_hints.get(key, ())
            matched_block = next((msg for msg in after_blocked if any(m in msg for m in markers)), None)
            if matched_block:
                self._update_item(idx, status="failed", percent=0, detail=matched_block, error=matched_block)
                with self._lock:
                    if matched_block not in self.errors:
                        self.errors.append(matched_block)

    def _install_one(self, idx, part):
        label = SETUP_LABELS.get(part, part)
        with self._lock:
            self.stage = f"正在处理第 {idx + 1} 项（共 {len(self.parts)} 项）：{label}"
        self._update_item(idx, status="installing", percent=0, detail=f"正在准备{label}…", error="")

        def handle_progress(info):
            phase = info.get("phase")
            if phase == "downloading":
                pct = info.get("percent")
                downloaded = int(info.get("downloaded") or 0)
                total = int(info.get("total") or 0)
                src = info.get("source") or ""
                if total:
                    size_text = f"{_human_size(downloaded)} / {_human_size(total)}"
                elif downloaded:
                    size_text = f"已下载 {_human_size(downloaded)}"
                else:
                    size_text = str(info.get("detail") or "正在连接…")
                detail = f"{src} · {size_text}" if src and src not in size_text else size_text
                self._update_item(idx, status="downloading", percent=pct, detail=detail)
            else:
                pct = info.get("percent")
                self._update_item(
                    idx, status="installing",
                    percent=pct if pct is not None else 0,
                    detail=info.get("detail") or f"正在安装{label}…",
                )

        try:
            result = run_install_part(
                part,
                asset_base_url=self.asset_base_url,
                on_progress=handle_progress,
                cancel=self.cancelled,
            )
        except UserError as error:
            msg = scrub(error)
            self._update_item(idx, status="failed", error=msg, detail=msg)
            with self._lock:
                self.errors.append(f"{label}：{msg}")
        except Exception as error:
            msg = f"{label}安装出错（{type(error).__name__}）：{scrub(error)}"
            self._update_item(idx, status="failed", error=msg, detail=msg)
            with self._lock:
                self.errors.append(msg)
        else:
            with self._lock:
                self.changed = True
            if part in ("script", "script-update") and result and (result.get("安装") or result.get("更新")):
                if self.on_script_changed:
                    self.on_script_changed()
            detail = "完成"
            if part == "certificate" and isinstance(result, dict) and result.get("安装到"):
                detail = f"已装入{result['安装到']}"
            elif part in ("script", "script-update") and isinstance(result, dict):
                detail = "已是最新版" if not result.get("安装") else "安装完成（首次使用需完全退出微信重开）"
            elif part == "downloader" and isinstance(result, dict) and result.get("下载器"):
                detail = str(result["下载器"])
            self._update_item(idx, status="done", percent=100, detail=detail)


def _find_windows_wechat():
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tencent" / "Weixin" / "Weixin.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tencent" / "WeChat" / "WeChat.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tencent" / "WeChat" / "WeChat.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Tencent" / "Weixin" / "Weixin.exe",
    ]
    for cand in candidates:
        if cand and cand.is_file():
            return cand
    try:
        import winreg

        for subkey in (r"Software\Tencent\Weixin", r"Software\Tencent\WeChat"):
            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root, subkey) as key:
                        install_path, _ = winreg.QueryValueEx(key, "InstallPath")
                        for exe_name in ("Weixin.exe", "WeChat.exe"):
                            exe = Path(install_path) / exe_name
                            if exe.is_file():
                                return exe
                except OSError:
                    pass
    except ImportError:
        pass
    return None


WINDOWS_WECHAT_PROCESSES = ("Weixin.exe", "WeChat.exe", "WeChatAppEx.exe")


def _win_wechat_running():
    for exe_name in WINDOWS_WECHAT_PROCESSES:
        rows = service.windows_tasklist(f"IMAGENAME eq {exe_name}")
        if rows is None or any(row[0].casefold() == exe_name.casefold() for row in rows):
            return True
    return False


def _macos_wechat_processes_alive():
    """检查微信主进程与内置网页进程（含 WeChatAppEx）是否仍有任一存活。"""
    for cmd in (
        ["pgrep", "-x", "WeChat"],
        ["pgrep", "-x", "WeChatAppEx"],
        ["pgrep", "-f", "/Applications/WeChat.app/"],
    ):
        try:
            if subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=3).returncode != 1:
                return True
        except (OSError, subprocess.TimeoutExpired):
            return True
    return False


CACHE_BACKUP_MARKER = ".wxc-workbench-cache-backup"
CACHE_BACKUP_MARKER_TEXT = "wxc-workbench-cache-backup-v1\n"


def _owned_cache_backup(path):
    if not path.is_dir() or path.is_symlink():
        return False
    marker = path / CACHE_BACKUP_MARKER
    try:
        return (
            marker.is_file() and not marker.is_symlink()
            and marker.read_text(encoding="utf-8") == CACHE_BACKUP_MARKER_TEXT
        )
    except (OSError, UnicodeError):
        return False


def _windows_wechat_profiles(home):
    profile_suffix = Path("radium/web/profiles")
    dirs = set()
    for key in ("APPDATA", "LOCALAPPDATA"):
        if os.environ.get(key):
            for app in ("WeChat", "Weixin"):
                dirs.add(Path(os.environ[key]) / "Tencent" / app / profile_suffix)
    documents = home / "Documents"
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            location, _ = winreg.QueryValueEx(key, "Personal")
            documents = Path(os.path.expandvars(location))
    except (ImportError, OSError):
        pass
    for item in ("WeChat Files", "Weixin Files", "xwechat_files"):
        data = documents / item
        dirs.add(data / profile_suffix)
        dirs.update(account / profile_suffix for account in data.glob("wxid_*") if account.is_dir())
    return sorted(dirs)


def clear_wechat_web_cache(*, home_dir=None, backup_root=None, wechat_running_checker=None):
    """确认微信完全退出后备份视频号网页缓存；不动聊天记录，成功后仅保留最近 1 份备份。"""
    windows = sys.platform == "win32"
    if not windows and sys.platform != "darwin":
        return {"ok": False, "unsupported": True, "message": "当前系统请按排查手册手动处理微信网页缓存。"}
    is_running = wechat_running_checker or (_win_wechat_running if windows else _macos_wechat_processes_alive)
    if is_running():
        quit_hint = (
            "右键点击屏幕右下角微信图标，选择「退出微信」"
            if windows else "切到微信按 ⌘Q 完全退出（看到程序坞小圆点消失）"
        )
        return {
            "ok": False,
            "wechatRunning": True,
            "message": f"检测到微信或内置网页进程仍在运行。请先{quit_hint}，再点一次「清理微信网页缓存」。",
        }
    home = Path(home_dir).expanduser() if home_dir else Path.home()
    if windows:
        # Only use known web profiles and never follow a redirected cache directory.
        caches = []
        for profiles in _windows_wechat_profiles(home):
            if not profiles.is_dir() or profiles.resolve() != profiles.absolute():
                continue
            caches.extend(p for p in sorted(profiles.glob("multitab_*/Cache"))
                          if p.is_dir() and p.resolve() == p.absolute())
    else:
        profiles_dir = (
            home / "Library" / "Containers" / "com.tencent.xinWeChat" / "Data"
            / "Documents" / "app_data" / "radium" / "web" / "profiles"
        )
        caches = (
            sorted(p for p in profiles_dir.glob("multitab_*/Cache")
                   if p.is_dir() and not p.is_symlink() and not p.parent.is_symlink())
            if profiles_dir.is_dir() else []
        )
    if not caches:
        return {
            "ok": True,
            "movedCount": 0,
            "backupDir": "",
            "message": "未发现需要处理的微信视频号网页缓存。请重新打开微信，点开「视频号」并随便点开一条视频。",
        }
    base_backup = Path(backup_root).expanduser() if backup_root else service.ensure_runtime()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest_root = base_backup / f"wechat-cache-backup-{stamp}"
    suffix = 1
    while dest_root.exists():
        suffix += 1
        dest_root = base_backup / f"wechat-cache-backup-{stamp}-{suffix}"
    dest_root.mkdir(parents=True, exist_ok=True)
    (dest_root / CACHE_BACKUP_MARKER).write_text(CACHE_BACKUP_MARKER_TEXT, encoding="utf-8")
    moved = 0
    for cache_dir in caches:
        if is_running():
            return {
                "ok": False,
                "wechatRunning": True,
                "movedCount": moved,
                "backupDir": str(dest_root),
                "message": f"微信已重新打开，清理已停止；已挪走 {moved} 份，备份在 {dest_root}。",
            }
        target = dest_root / f"{cache_dir.parent.name}__Cache"
        if target.exists():
            target = dest_root / f"{moved}-{cache_dir.parent.name}__Cache"
        try:
            shutil.move(str(cache_dir), str(target))
        except (OSError, shutil.Error):
            return {
                "ok": False,
                "movedCount": moved,
                "failedItem": str(cache_dir),
                "backupDir": str(dest_root),
                "message": f"{cache_dir.parent.name} 缓存挪走失败，后续已停止；已挪走 {moved} 份，备份在 {dest_root}。",
            }
        moved += 1
    for old_backup in base_backup.glob("wechat-cache-backup-*"):
        if old_backup == dest_root or not _owned_cache_backup(old_backup):
            continue
        try:
            shutil.rmtree(old_backup)
        except (OSError, shutil.Error):
            pass
    return {
        "ok": True,
        "movedCount": moved,
        "backupDir": str(dest_root),
        "message": f"已将 {moved} 份微信视频号网页缓存挪至备份目录（不动聊天记录，仅保留最近 1 份备份）。请现在重新打开微信，点开「视频号」并随便点开一条视频。",
    }


MANUAL_QUIT_HINT = (
    "系统没有允许工作台自动退出微信。请切到微信按 Command+Q 完全退出，"
    "退出后工作台会自动清理视频号网页缓存并帮你重新打开微信。"
)
# 本机助手正式运行时由 server.py 打开；自动测试保持关闭，免得动到这台电脑真实的微信。
AUTO_FIX_AFTER_MANUAL_QUIT = False
MANUAL_QUIT_POLL_SECONDS = 1.5
# 重开微信后等这么久还没连上，网页才露出「清理微信网页缓存」按钮
CACHE_CLEAR_AFTER_RESTART_SECONDS = 60


def _clear_cache_quietly(cache_cleaner, alive_fn):
    """微信已退干净时挪走视频号网页缓存；出错不影响重开微信。返回给用户看的一句话（可能为空）。"""
    try:
        if cache_cleaner is not None:
            res = cache_cleaner()
        else:
            res = clear_wechat_web_cache(wechat_running_checker=alive_fn)
    except Exception:  # noqa: BLE001 清缓存失败也继续重开
        return "缓存清理未完成；如有已挪走的缓存，备份在 ~/.wx-channels/。"
    if isinstance(res, dict):
        if res.get("ok") and res.get("movedCount"):
            return "已自动清理视频号网页缓存（有备份，不动聊天记录）。"
        if not res.get("ok") and res.get("message"):
            return str(res["message"])
    return ""


def _open_wechat_mac():
    try:
        opened = subprocess.run(["/usr/bin/open", "-a", "WeChat"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6)
        if opened.returncode != 0:
            opened = subprocess.run(["/usr/bin/open", "-b", "com.tencent.xinWeChat"],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return opened.returncode == 0


def _finish_wechat_restart(cancel=None, *, alive_fn, cache_cleaner=None, can_open=None, after_cache=None):
    cache_note = _clear_cache_quietly(cache_cleaner, alive_fn)
    if after_cache is not None:
        after_cache()
    if cancel and cancel.is_set():
        return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
    already_running = alive_fn()
    if cancel and cancel.is_set():
        return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
    if can_open is not None and not can_open():
        return {"ok": False, "message": cache_note + "本次搜索已结束或已取消，不再重开微信。"}
    if cancel and cancel.is_set():
        return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
    if already_running:
        return {
            "ok": True,
            "alreadyRunning": True,
            "message": cache_note + "微信已打开。请点开「视频号」并随便点开一条视频，连上后会自动开始搜索。",
        }
    if not _open_wechat_mac():
        return {
            "ok": False,
            "message": cache_note + "没能自动打开微信，请你自己从启动台或程序坞点开微信，再打开「视频号」。",
        }
    return {
        "ok": True,
        "message": cache_note + "微信已重新打开。请在微信左侧点开「视频号」并随便点开一条视频，连上后会自动开始搜索。",
    }


def restart_wechat_app(cancel=None, *, settle_seconds=WECHAT_RESTART_SETTLE_SECONDS, process_alive_fn=None,
                       cache_cleaner=None, can_open=None):
    """经用户点击后温和退出并重开电脑微信。等所有微信进程（含 WeChatAppEx）退出后再多等 5 秒。

    Mac 上微信退干净后顺手备份视频号网页缓存，只保留最近 1 份，免得微信沿用没装组件的旧页面。
    """
    if sys.platform == "darwin":
        alive_fn = process_alive_fn or _macos_wechat_processes_alive
        running = alive_fn()
        if running:
            try:
                quit_res = subprocess.run(
                    ["/usr/bin/osascript", "-e", 'tell application "WeChat" to quit'],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "message": "请求退出微信等待超时。请手动切到微信按 Command+Q，看到程序坞小圆点消失后再打开微信。",
                }
            except OSError:
                return {
                    "ok": False,
                    "message": "无法调用系统退出命令。请手动切到微信按 Command+Q，看到程序坞小圆点消失后再打开微信。",
                }
            if quit_res.returncode != 0:
                return {
                    "ok": False,
                    "message": MANUAL_QUIT_HINT,
                }
            deadline = time.monotonic() + WECHAT_QUIT_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if cancel and cancel.is_set():
                    return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
                if not alive_fn():
                    running = False
                    break
                time.sleep(0.4)
            if running:
                return {
                    "ok": False,
                    "message": "微信或内置网页进程还没有完全退出（可能正有窗口没关）。请手动切到微信按 Command+Q，看到程序坞小圆点消失后再打开微信。",
                }
            settle_until = time.monotonic() + max(0.0, float(settle_seconds))
            while time.monotonic() < settle_until:
                if cancel and cancel.is_set():
                    return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
                time.sleep(min(0.25, max(0.01, settle_until - time.monotonic())))
        return _finish_wechat_restart(
            cancel, alive_fn=alive_fn, cache_cleaner=cache_cleaner, can_open=can_open,
        )

    if sys.platform == "win32":
        if cancel and cancel.is_set():
            return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
        target = _find_windows_wechat()
        if not target:
            return {
                "ok": False,
                "message": "未找到微信安装路径，未自动关闭微信。请先在屏幕右下角微信图标上右键选择「退出微信」，再手动打开微信并进入「视频号」。",
            }
        alive_fn = process_alive_fn or _win_wechat_running
        if alive_fn():
            for exe_name in WINDOWS_WECHAT_PROCESSES:
                if cancel and cancel.is_set():
                    return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
                try:
                    run_command(["taskkill", "/IM", exe_name, "/T"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            deadline = time.monotonic() + WECHAT_QUIT_TIMEOUT_SECONDS
            while alive_fn():
                if time.monotonic() >= deadline:
                    return {
                        "ok": False,
                        "message": "微信或内置网页进程还没有完全退出。请在屏幕右下角微信图标上右键选择「退出微信」，然后再试。",
                    }
                if cancel and cancel.wait(0.4):
                    return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
                if not cancel:
                    time.sleep(0.4)
            if cancel and cancel.wait(settle_seconds):
                return {"ok": False, "message": "已取消本次搜索，不再重开微信。"}
            if not cancel:
                time.sleep(settle_seconds)
        if (cancel and cancel.is_set()) or (can_open and not can_open()):
            return {"ok": False, "message": "本次搜索已结束或已取消，不再重开微信。"}
        cache_note = _clear_cache_quietly(cache_cleaner, alive_fn)
        if (cancel and cancel.is_set()) or (can_open and not can_open()):
            return {"ok": False, "message": cache_note + "本次搜索已结束或已取消，不再重开微信。"}
        if not alive_fn():
            try:
                proc = subprocess.Popen([str(target)], **windows_process_options({}))
                time.sleep(0.3)
                if proc.poll() not in (None, 0):
                    raise OSError("微信进程提前退出")
            except OSError:
                return {
                    "ok": False,
                    "message": cache_note + "没能自动打开微信。请双击桌面上的微信图标重新打开，再点开「视频号」。",
                }
        return {
            "ok": True,
            "message": cache_note + "微信已打开。请在微信里打开「视频号」并随便点开一条视频。",
        }

    return {"ok": False, "message": "当前系统不支持自动重开微信，请手动退出微信再重新打开。"}


def auto_download_parameters(body, default_limit):
    if body.get("autoDownload") is not True:
        return None
    limit = body.get("downloadLimit", default_limit)
    if type(limit) is not int or limit < 1:
        raise RequestError(400, "请检查顺便下载条数。")
    return {"count": limit, "estimatedBytes": limit * AUTO_DOWNLOAD_ESTIMATE_BYTES}


def search_parameters(body):
    raw = body.get("keywords")
    if (not isinstance(raw, list) or not 1 <= len(raw) <= radar.MAX_TOTAL_PAGES
            or any(not isinstance(word, str) or not word.strip() or len(word) > 100 for word in raw)):
        raise RequestError(400, "请输入 1 到 20 个关键词，每个最多 100 字。")
    unique = {}
    for word in raw:
        unique.setdefault(word.strip().casefold(), word.strip())
    limit = body.get("limit")
    sort_by = body.get("sort")
    if type(limit) is not int or limit < 1 or not isinstance(sort_by, str) or sort_by not in excel.RADAR_SORTS:
        raise RequestError(400, "请检查最多找的条数和排序。")
    days = body.get("days", 0)
    start, end = body.get("from", ""), body.get("to", "")
    if type(days) is not int or days not in (0, 7, 30, 365) or not isinstance(start, str) or not isinstance(end, str):
        raise RequestError(400, "请检查发布时间范围。")
    if not days and (not start or not end):
        raise RequestError(400, "请同时填写开始和结束日期。")
    start, end = resolve_range(days, start, end)
    return list(unique.values()), start, end, limit, sort_by


def account_search_parameters(body):
    keyword = str((body or {}).get("keyword") or "").strip()
    if not keyword or len(keyword) > 100:
        raise RequestError(400, "请输入 1 到 100 字的博主昵称关键词。")
    pages = (body or {}).get("pages", 2)
    if type(pages) is not int or not 1 <= pages <= 5:
        raise RequestError(400, "搜博主翻页数只能设 1 到 5 页。")
    return keyword, pages


def pool_refresh_parameters(body, *, default_usernames=None, default_names=None):
    payload = body if isinstance(body, dict) else {}
    raw_users = payload.get("usernames")
    if raw_users is None and default_usernames is not None:
        raw_users = list(default_usernames)
    if not isinstance(raw_users, list) or not raw_users:
        raise RequestError(400, "请至少选择一位要刷新的博主。")
    usernames = []
    seen = set()
    for item in raw_users:
        if not isinstance(item, str) or not item.strip():
            raise RequestError(400, "博主账号标识无效。")
        clean = item.strip()
        if clean not in seen:
            seen.add(clean)
            usernames.append(clean)
    if len(usernames) > 100:
        raise RequestError(400, "一次最多刷新 100 位博主。")

    sort_by = str(payload.get("sort") or "forward").strip()
    if sort_by not in excel.RADAR_SORTS:
        raise RequestError(400, "请检查排序方式。")
    days = payload.get("days", 30)
    start, end = payload.get("from", ""), payload.get("to", "")
    valid_days = days == "all" or (type(days) is int and days in (0, 7, 30, 365))
    if not valid_days or not isinstance(start, str) or not isinstance(end, str):
        raise RequestError(400, "请检查发布时间范围。")
    if days == "all":
        start, end = None, None
    else:
        if not days and (not start or not end):
            raise RequestError(400, "请同时填写开始和结束日期。")
        start, end = resolve_range(days, start, end)
    per_account_limit = payload.get("perAccountLimit", 50)
    if type(per_account_limit) is not int or not 1 <= per_account_limit <= 500:
        raise RequestError(400, "每位最多只能填 1 到 500 条。")

    names = dict(default_names or {})
    raw_names = payload.get("names")
    if isinstance(raw_names, dict):
        for k, v in raw_names.items():
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip():
                names[k.strip()] = v.strip()
    include_pinned = bool(payload.get("includePinned"))
    return usernames, start, end, sort_by, include_pinned, names, per_account_limit


def link_parse_parameters(body):
    payload = body if isinstance(body, dict) else {}
    raw_text = payload.get("text")
    if not isinstance(raw_text, str):
        raw_text = "" if raw_text is None else str(raw_text)
    parsed = radar.extract_sph_links(raw_text, max_count=50)
    if not parsed["valid"]:
        raise RequestError(400, "没找到视频号链接")
    return parsed["valid"], parsed["invalid"], parsed["truncated"], parsed["total_valid"]


def public_work(work):
    counts = work["数据"]
    keywords = work["命中关键词"]
    return {
        "id": work["作品ID"], "date": work.get("发布日期") or "",
        "published": work.get("发布时间") or work.get("发布日期") or "",
        "blogger": work.get("博主") or "", "bloggerUsername": work.get("博主username") or "",
        "desc": work.get("视频描述") or "",
        "shortTitle": work.get("封面标题") if work.get("封面标题来源") == "平台短标题" else "",
        "keywords": keywords, "hitCount": len(keywords),
        "tags": work.get("话题", []), "duration": work.get("时长秒") or 0,
        "coverUrl": tasks.wechat_cover_url(work.get("_coverUrl")),
        "forward": counts.get("转发"), "fav": counts.get("红心"),
        "like": counts.get("点赞"), "comment": counts.get("评论"),
    }


def _build_next_steps(error_code, error_message):
    if error_code == "page_timeout":
        return ["保持工作台页面开着，再点击「搜索视频」。已搜到的作品可以先查看或导出。"]
    if error_code == "downloader_busy":
        return [
            "检查是不是开着 WorkBuddy 技能或终端下载窗口，等它结束并恢复上网设置；",
            "如果没有别人在抓数据，确认关掉占用 2022/2023 端口的程序后再点「重试搜索」。",
        ]
    if error_code == "wechat_restart_required":
        return [
            "保持微信视频号页面不要关，点击「帮我重开微信」（或手动按 Command+Q 完全退出后再重开）；",
            "打开微信左侧「视频号」并随便点开一条视频，再回来点「重试搜索」。",
        ]
    if error_code == "channels_disconnected":
        return [
            "打开电脑微信，点进左侧「视频号」并随便打开一条视频；",
            "如果是首次使用一直连不上，建议按 Command+Q 完全退出微信再重开一次。",
        ]
    if error_code == "probe_error":
        return [
            "已连上微信，但关键词组件探活出错，请在微信里刷新一下视频号页面或点「帮我重开微信」；",
            "重新打开视频号后再点下方「重试搜索」，若仍不行请下载排查手册交给 AI 助手。",
        ]
    if error_code == "partial_result":
        return [
            "当前列表中已保留搜到的作品，可直接筛选、勾选并导出 Excel；",
            "按上面记录的失败关键词或原因调整后，可再次点击「搜索视频」补充。",
        ]
    if error_code == "scene19_unavailable":
        return [
            "微信内部关键词搜索入口暂时不可用，可以下载排查手册发给你的 AI 助手；",
            "或者改用 WorkBuddy 的「视频号关键词选题雷达」技能提供的备用方案按博主拉作品。",
        ]
    if error_code == "recovery_failed":
        return [
            "如果系统代理仍指向 127.0.0.1:2023，请按上方提示恢复；",
            "下载排查手册，按第 8 层核对恢复结果。",
        ]
    if "取消" in error_message:
        return ["想继续找视频时，随时点击「搜索视频」重新开始即可。"]
    return [
        "确认电脑网络畅通、微信已打开视频号页面；",
        "点下方「重试搜索」；若多次失败，点「下载排查手册」发给你的 AI 助手排查。",
    ]


class Search:
    _search_stage = "搜索和翻页"

    def __init__(self, owner, parameters, *, needs_wechat_restart=False, on_connected=None,
                 on_recovery_status=None, api_factory=None, blocked_usernames=None):
        self.id = secrets.token_urlsafe(24)
        self.owner = owner
        self.parameters = parameters
        self.needs_wechat_restart = bool(needs_wechat_restart)
        self.on_connected = on_connected
        self.on_recovery_status = on_recovery_status
        self.api_factory = api_factory
        self.blocked_usernames = blocked_usernames
        self.lease = time.monotonic() + LEASE_SECONDS
        self.deadline = None
        self.downloader_pid = None
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.phase = "starting"
        self.stage = "等待启动下载器"
        self.wechat_wait_limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS
        self.wechat_wait_started = None
        self.wechat_notice = ""
        self.cache_clear_suggested = False
        self.last_scene19_reason = ""
        self.last_scene19_advice = ""
        self.progress = None
        self.error = ""
        self.error_code = ""
        self.next_steps = []
        self.recovery = ""
        self.network_changed = False
        self.result = None
        self.page_disconnected = False
        self.radar_folder = None
        self.radar_folders = {}
        self.auto_download_limit = 0
        self.auto_download_pending = False
        self.auto_download_decision = ""
        self.auto_download_decision_deadline = 0.0
        self.auto_download_seconds = 0
        self.auto_download_concurrency = tasks.DEFAULT_DOWNLOAD_CONCURRENCY
        self.auto_download_lookup_interval = tasks.DOWNLOAD_LOOKUP_INTERVAL
        self.auto_download_seconds_per_item = 10.0
        self.auto_download_history_count = 0
        self.auto_download_time_note = "按每条约 10 秒估"
        self.auto_download_batch_id = ""
        self.auto_download_radar_folder = ""
        self.auto_download_error = ""
        self.auto_download_batch = None
        self.auto_download_close_reason = ""
        self.on_auto_download_timeout = None
        self.session_cleaned = False
        self.sleep_anchor = (time.time(), time.monotonic())
        self.session_cleanup_lock = threading.RLock()
        self.materialize_lock = threading.Lock()
        self._lock = threading.Lock()
        self.restart_lock = threading.Lock()
        self._quit_watch_at = 0.0
        self._wechat_seen_alive = False
        self._manual_quit_handled = False
        self.wechat_restarted_at = None

    def resumed_from_sleep(self):
        return tasks.sleep_detected(self.sleep_anchor)

    def checkpoint(self, delay=0, *, check_page=True):
        # 等待时通过模拟/真实延时，再按当前租约判断网页是否已断开。
        if self.cancelled.wait(delay):
            raise UserError("本次搜索已取消。")
        if check_page and time.monotonic() > self.lease:
            raise PageDisconnected(SEARCH_PAGE_TIMEOUT)
        if self.resumed_from_sleep():
            raise UserError("检测到电脑曾休眠，已中断搜索，正在恢复上网设置。")
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise UserError(f"{self.stage}超时。")
        if self.downloader_pid and not service.pid_alive(self.downloader_pid):
            raise UserError("下载器意外退出，正在恢复上网设置。")

    def finishing_checkpoint(self, delay=0):
        self.checkpoint(delay, check_page=False)

    def run(self):
        try:
            self.checkpoint()
            with service.runtime_lock():
                self.run_locked()
        except PageDisconnected as error:
            self.error = scrub(error)
            self.error_code = "page_timeout"
            self.next_steps = _build_next_steps(self.error_code, self.error)
        except UserError as error:
            self.error = scrub(error)
            if not self.error_code:
                if "取消" in self.error:
                    self.error_code = "cancelled"
                elif "端口被别的程序占着" in self.error:
                    self.error_code = "downloader_busy"
                else:
                    self.error_code = "search_failed"
            self.next_steps = _build_next_steps(self.error_code, self.error)
        except Exception as error:
            self.error = f"{self.stage}出错（{type(error).__name__}）。{GUIDE_HINT}"
            self.error_code = "unexpected_error"
            self.next_steps = _build_next_steps(self.error_code, self.error)
        finally:
            self.phase = "done"
            self.done.set()
            if self.recovery:
                try:
                    print(self.recovery, flush=True)
                except OSError:
                    pass

    def _can_reopen_wechat(self):
        with self._lock:
            allowed = (
                not self.done.is_set() and not self.cancelled.is_set()
                and self.phase == "waiting_wechat" and time.monotonic() <= self.lease
            )
            downloader_pid = self.downloader_pid
        if not allowed:
            return False
        if downloader_pid is not None and not service.pid_alive(downloader_pid):
            return False
        with self._lock:
            return (
                not self.done.is_set() and not self.cancelled.is_set()
                and self.phase == "waiting_wechat" and time.monotonic() <= self.lease
            )

    def _watch_manual_wechat_quit(self):
        """等微信连接期间，用户自己完全退出了微信：自动挪走视频号网页缓存并重新打开微信（每次搜索最多一次）。"""
        if not AUTO_FIX_AFTER_MANUAL_QUIT or sys.platform != "darwin" or self._manual_quit_handled:
            return
        now = time.monotonic()
        if now - self._quit_watch_at < MANUAL_QUIT_POLL_SECONDS:
            return
        self._quit_watch_at = now
        if _macos_wechat_processes_alive():
            self._wechat_seen_alive = True
            return
        if not self._wechat_seen_alive:
            return
        if not self.restart_lock.acquire(blocking=False):
            # 正在走「帮我重开微信」，由它负责；之后要重新看到微信开着才算
            self._wechat_seen_alive = False
            return
        try:
            if not self._can_reopen_wechat():
                return
            self._manual_quit_handled = True
            self.wechat_notice = "检测到微信已退出，正在清理视频号网页缓存并重新打开微信…"
            # 一看到退出就先清缓存，免得用户自己很快又点开微信、错过清理的时机
            outcome = _finish_wechat_restart(
                self.cancelled,
                alive_fn=_macos_wechat_processes_alive,
                can_open=self._can_reopen_wechat,
                after_cache=lambda: self.checkpoint(WECHAT_RESTART_SETTLE_SECONDS),
            )
            if outcome.get("ok"):
                self.wechat_restarted_at = time.monotonic()
            if not self.cancelled.is_set():
                self.wechat_notice = outcome["message"]
        finally:
            self.restart_lock.release()

    def _wait_for_wechat_and_probe(self, api, launch):
        with self._lock:
            self.phase = "waiting_wechat"
            self.stage = "等待微信视频号连接"
            self.wechat_wait_started = time.monotonic()
            self.wechat_wait_limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS
        probe_hint_sent = False
        probe_error_streak = 0
        last_probe_error = ""
        first_connected_at = None

        while True:
            self.checkpoint()
            elapsed = time.monotonic() - self.wechat_wait_started
            limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS
            self.wechat_wait_limit = limit
            if elapsed >= limit:
                if last_probe_error:
                    self.error_code = "probe_error"
                    raise UserError(
                        f"已连上微信视频号，但探活组件持续异常（{last_probe_error}）。请刷新视频号页面或重开微信后再试。"
                    )
                if self.cache_clear_suggested:
                    self.error_code = "scene19_unavailable"
                    raise StructuredUserError(
                        self.last_scene19_reason or "关键词搜视频暂时不可用",
                        {"原因": self.last_scene19_reason or "关键词搜视频暂时不可用", "建议操作": self.last_scene19_advice},
                    )
                if self.needs_wechat_restart:
                    self.error_code = "wechat_restart_required"
                    raise UserError(
                        "等待 3 分钟仍未检测到微信视频号。首次使用或更新组件后，需要保持工作台打开并完全退出微信再重开，然后点开「视频号」页面。"
                    )
                self.error_code = "channels_disconnected"
                raise UserError("等待 3 分钟仍未连上微信视频号。请在电脑微信打开「视频号」并随便点开一条视频再试。")
            if not service.pid_alive(launch["pid"]):
                raise UserError("下载器意外退出，正在恢复上网设置。")

            self._watch_manual_wechat_quit()
            if api.channels_connected():
                if first_connected_at is None:
                    first_connected_at = time.monotonic()
                probe_res = radar.probe(api)
                if probe_res.get("可用"):
                    if self.on_connected:
                        self.on_connected()
                    return
                code = probe_res.get("状态码")
                if code == "probe_error":
                    probe_error_streak += 1
                    last_probe_error = str(probe_res.get("说明") or "探活返回异常")
                    if probe_error_streak >= 3:
                        self.error_code = "probe_error"
                        raise UserError(
                            f"已连上微信视频号，但关键词搜索组件探测失败（{last_probe_error}）。请刷新视频号页面或重开微信后再试。"
                        )
                else:
                    probe_error_streak = 0
                    last_probe_error = ""
                    if code == "wechat_restart_required":
                        self.needs_wechat_restart = True
                        self.wechat_wait_limit = FIRST_WECHAT_WAIT_SECONDS
                        if not probe_hint_sent:
                            self.wechat_notice = "检测到微信视频号还没加载关键词组件，请点「帮我重开微信」后打开视频号页面。"
                            probe_hint_sent = True
                    elif (code == "scene19_unavailable"
                          and time.monotonic() - first_connected_at < PROBE_WARMUP_SECONDS):
                        self.checkpoint(1)
                        continue
                    elif code == "scene19_unavailable":
                        if sys.platform in ("darwin", "win32") and probe_res.get("可清缓存修复"):
                            with self._lock:
                                self.cache_clear_suggested = True
                                self.last_scene19_reason = str(probe_res.get("说明") or "关键词搜视频暂时不可用")
                                self.last_scene19_advice = str(probe_res.get("建议操作") or "")
                                self.wechat_notice = (
                                    "检测到微信可能缓存了旧版视频号脚本（搜索入口未就绪）。"
                                    "请点下方「清理微信网页缓存」，清完重开微信并打开视频号即可继续。"
                                )
                            self.checkpoint(1)
                            continue
                        self.error_code = "scene19_unavailable"
                        raise StructuredUserError(
                            probe_res.get("说明") or "关键词搜视频暂时不可用",
                            {"原因": probe_res.get("说明"), "建议操作": probe_res.get("建议操作")},
                        )
                    elif code in ("script_missing", "script_conflict", "script_unreadable"):
                        self.error_code = code
                        raise UserError(probe_res.get("说明") or "关键词搜索组件异常，请重新检查本机环境。")
            self.checkpoint(0.5)

    def _wait_for_wechat_only(self, api, launch):
        with self._lock:
            self.phase = "waiting_wechat"
            self.stage = "等待微信视频号连接"
            self.wechat_wait_started = time.monotonic()
            self.wechat_wait_limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS

        while True:
            self.checkpoint()
            elapsed = time.monotonic() - self.wechat_wait_started
            limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS
            self.wechat_wait_limit = limit
            if elapsed >= limit:
                if self.needs_wechat_restart:
                    self.error_code = "wechat_restart_required"
                    raise UserError(
                        "等待 3 分钟仍未检测到微信视频号。首次使用或更新组件后，需要保持工作台打开并完全退出微信再重开，然后点开「视频号」页面。"
                    )
                self.error_code = "channels_disconnected"
                raise UserError("等待 3 分钟仍未连上微信视频号。请在电脑微信打开「视频号」并随便点开一条视频再试。")
            if not service.pid_alive(launch["pid"]):
                raise UserError("下载器意外退出，正在恢复上网设置。")
            self._watch_manual_wechat_quit()
            if api.channels_connected():
                if self.on_connected:
                    self.on_connected()
                return
            self.checkpoint(0.5)

    def _include_search_work(self, work):
        if self.blocked_usernames is None:
            return True
        return str(work.get("博主username") or "").strip() not in self.blocked_usernames()

    def _run_search(self, api):
        self.deadline = time.monotonic() + SEARCH_SECONDS
        keywords, start, end, limit, sort_by = self.parameters

        def on_progress(info):
            with self._lock:
                self.progress = dict(info)

        return radar.search_videos(
            keywords, start, end, None, sort_by=sort_by, api=api,
            max_results=limit, checkpoint=self.checkpoint, finish_checkpoint=self.finishing_checkpoint,
            on_progress=on_progress, include_cover=True, include_work=self._include_search_work,
        )

    def run_locked(self):
        if service.port_open(service.API_PORT) or service.port_open(service.PROXY_PORT):
            self.error_code = "downloader_busy"
            raise UserError("下载器已由其他任务启动。请在原来的工具里结束本次使用，再回工作台搜索。")
        self.checkpoint()
        with self._lock:
            self.phase = "starting"
            self.stage = "启动下载器"
        launch = None
        reused = False
        backup_written = False
        owned_pid = None
        started_by_us = False

        def mark_backup():
            nonlocal backup_written
            backup_written = True
            self.network_changed = True

        try:
            launch = service.start(owner_pid=os.getpid(), checkpoint=self.checkpoint, on_backup=mark_backup)
            if launch.get("复用"):
                reused = True
                self.error_code = "downloader_busy"
                raise UserError("另一个工具刚启动了下载器，请在原工具中结束后再试。")
            started_by_us = True
            self.network_changed = True
            owned_pid = launch.get("pid")
            self.downloader_pid = owned_pid
            if not launch.get("下载器意外退出时自动恢复网络"):
                raise UserError("自动恢复程序没有启动，本次连接已结束。")

            # 搜索请求要经过微信页面转一道，刚打开的页面第一次可能要 3 秒以上，不能按本机状态查询的标准卡
            api = self.api_factory() if self.api_factory else Api(timeout=SEARCH_API_TIMEOUT_SECONDS)
            self._wait_for_wechat_and_probe(api, launch)

            with self._lock:
                self.phase = "searching"
                self.stage = self._search_stage
            result = self._run_search(api)
            self.page_disconnected = bool(result.get("网页已断开")) or (
                self.auto_download_limit > 0 and time.monotonic() > self.lease
            )
            with self._lock:
                self.phase = "finishing"
                self.stage = "正在整理已搜结果"
            self.finishing_checkpoint()
            self.result = result
        except StructuredUserError as error:
            payload = error.payload or {}
            if not self.error_code:
                self.error_code = str(payload.get("状态码") or "scene19_unavailable")
            reason = str(payload.get("原因") or str(error))
            advice = str(payload.get("建议操作") or "")
            if advice and advice not in reason:
                self.error = scrub(f"{reason}。{advice}")
            else:
                self.error = scrub(reason)
            if payload.get("恢复状态") == "旧备份恢复未核对" or self.error_code == "recovery_failed":
                manual = str(payload.get("手动处理") or service.manual_restore_hint())
                self.network_changed = True
                self.recovery = f"旧备份恢复未核对（上网设置未能核对一致）。{manual}。{GUIDE_HINT}"
                if self.on_recovery_status:
                    self.on_recovery_status(False, self.recovery)
            self.next_steps = _build_next_steps(self.error_code, self.error)
        finally:
            keep_for_download = bool(
                self.auto_download_limit > 0 and self.result is not None and not self.error
                and not self.page_disconnected
                and not reused and (backup_written or owned_pid is not None or started_by_us)
            )
            if keep_for_download:
                with self._lock:
                    self.stage = "确认并下载"
            else:
                self.downloader_pid = None
            if not keep_for_download and not reused and (backup_written or owned_pid is not None or started_by_us):
                self.network_changed = True
                self.session_cleaned = True
                with self._lock:
                    self.phase = "restoring"
                    self.stage = "恢复并核对上网设置"
                outcome = service.stop_verified()
                if outcome["全部正常"]:
                    self.recovery = "已结束连接并核对上网设置。"
                    if self.on_recovery_status:
                        self.on_recovery_status(True, "")
                else:
                    self.recovery = tasks.recovery_failure_message(outcome)
                    if not outcome.get("上网设置已核对"):
                        self.error = self.error or "上网设置恢复需要处理。"
                        self.error_code = "recovery_failed"
                    elif not self.result and not self.error:
                        self.error = self.recovery
                        self.error_code = "downloader_busy"
                    self.next_steps = _build_next_steps("recovery_failed", self.error)
                    if self.on_recovery_status:
                        self.on_recovery_status(bool(outcome.get("上网设置已核对")), self.recovery)

    def _sync_auto_download_batch(self):
        batch = self.auto_download_batch
        if batch is None:
            return None
        snapshot = batch.snapshot()
        if batch.session_finished or (snapshot["done"] and not self.downloader_pid):
            with self._lock:
                self.recovery = snapshot["recovery"]
                self.downloader_pid = None
                self.session_cleaned = True
                if snapshot["recoveryFailed"]:
                    self.auto_download_error = snapshot["recovery"]
        return snapshot

    def visible_result(self):
        if self.result is None or self.blocked_usernames is None:
            return self.result, 0
        blocked = set(self.blocked_usernames() or ())
        works = self.result.get("作品") or {}
        if not blocked or not isinstance(works, dict):
            return self.result, 0
        visible = {
            wid: work for wid, work in works.items()
            if str(work.get("博主username") or "").strip() not in blocked
        }
        hidden = len(works) - len(visible)
        if not hidden:
            return self.result, 0
        result = dict(self.result)
        result["作品"] = visible
        return result, hidden

    def snapshot(self):
        batch_snapshot = self._sync_auto_download_batch()
        with self._lock:
            progress_copy = dict(self.progress) if self.progress else None
            phase = self.phase
            stage = self.stage
            wechat_notice = self.wechat_notice
            needs_restart = self.needs_wechat_restart
            wait_limit = self.wechat_wait_limit
            wait_started = self.wechat_wait_started
            cache_clear_suggested = self.cache_clear_suggested
            restarted_at = self.wechat_restarted_at
        if not self.done.is_set() or phase == "restoring":
            current = time.monotonic()
            with self._lock:
                self.lease = current + LEASE_SECONDS
            elapsed = int(current - wait_started) if wait_started else 0
            return {
                "done": False,
                "phase": phase,
                "stage": stage,
                "needsWechatRestart": needs_restart,
                "wechatWaitElapsed": elapsed,
                "cacheClearSuggested": cache_clear_suggested,
                "cacheClearAvailable": bool(
                    cache_clear_suggested
                    or (restarted_at is not None and current - restarted_at >= CACHE_CLEAR_AFTER_RESTART_SECONDS)
                ),
                "wechatWaitLimit": wait_limit,
                "wechatNotice": wechat_notice,
                "progress": progress_copy,
            }
        timed_out = False
        current = time.monotonic()
        with self._lock:
            if (self.auto_download_limit > 0 and not self.auto_download_decision
                    and self.auto_download_decision_deadline
                    and current >= self.auto_download_decision_deadline):
                self.auto_download_decision = "timeout"
                self.auto_download_close_reason = "timeout"
                timed_out = True
            decision = self.auto_download_decision
            if decision in ("", "repairing") and not self.cancelled.is_set():
                self.lease = current + LEASE_SECONDS
            remaining = max(0, int(self.auto_download_decision_deadline - current))
        if timed_out and self.on_auto_download_timeout:
            self.on_auto_download_timeout()
        payload = {
            "done": True,
            "id": self.id,
            "phase": "done",
            "error": self.error,
            "errorCode": self.error_code,
            "nextSteps": list(self.next_steps),
            "networkChanged": self.network_changed,
            "recovery": self.recovery,
            "autoDownloadPending": self.auto_download_pending,
            "autoDownloadRequested": self.auto_download_limit > 0,
            "autoDownloadConfirmation": self.auto_download_limit > 0 and decision == "" and not self.session_cleaned,
            "autoDownloadDecision": decision,
            "autoDownloadDecisionRemaining": remaining if decision == "" else 0,
            "autoDownload": decision == "yes",
            "autoDownloadLimit": self.auto_download_limit,
            "autoDownloadEstimateSeconds": self.auto_download_seconds,
            "autoDownloadSecondsPerItem": self.auto_download_seconds_per_item,
            "autoDownloadConcurrency": self.auto_download_concurrency,
            "autoDownloadLookupInterval": self.auto_download_lookup_interval,
            "autoDownloadHistoryCount": self.auto_download_history_count,
            "autoDownloadTimeNote": self.auto_download_time_note,
            "autoDownloadBatchId": self.auto_download_batch_id,
            "autoDownloadBatchDone": bool(batch_snapshot and batch_snapshot["done"]),
            "autoDownloadBatchPhase": batch_snapshot["phase"] if batch_snapshot else "",
            "autoDownloadError": self.auto_download_error,
            "radarFolder": self.auto_download_radar_folder,
        }
        if self.result is not None:
            result, added_hidden = self.visible_result()
            hidden_blocked = int(result.get("屏蔽作品数") or 0) + added_hidden
            is_partial = result.get("停止原因") == "partial"
            notes = list(result.get("不完整原因") or []) if is_partial else []
            payload.update({
                "rows": [public_work(work) for work in result["作品"].values()],
                "note": " ".join([result["提醒"], *notes]),
                "captured": result["抓取时间"],
                "keywords": result["搜索关键词"],
                "partial": is_partial,
                "partialReasons": notes,
                "keywordStats": list(result.get("各关键词统计") or []),
                "hiddenBlockedCount": hidden_blocked,
            })
            if is_partial and not payload["nextSteps"]:
                payload["nextSteps"] = _build_next_steps("partial_result", result.get("提醒") or "")
        return payload


class AccountSearchJob(Search):
    _search_stage = "搜索博主账号"

    def __init__(self, *args, avatar_cache, **kwargs):
        super().__init__(*args, **kwargs)
        self.avatar_cache = avatar_cache

    def visible_accounts(self):
        accounts = (self.result or {}).get("候选账号") or []
        if self.blocked_usernames is None:
            return accounts, 0
        blocked = set(self.blocked_usernames() or ())
        visible = [account for account in accounts if str(account.get("username") or "") not in blocked]
        return visible, len(accounts) - len(visible)

    def run_locked(self):
        super().run_locked()
        if self.result is not None and not self.error:
            accounts, _ = self.visible_accounts()
            self.avatar_cache.capture(accounts, self.cancelled)
            for account in self.result.get("候选账号") or []:
                account.pop("headUrl", None)

    def _wait_for_wechat_and_probe(self, api, launch):
        self._wait_for_wechat_only(api, launch)

    def _run_search(self, api):
        self.deadline = time.monotonic() + SEARCH_SECONDS
        keyword, pages = self.parameters
        res = radar.search_accounts(keyword, pages=pages, api=api, checkpoint=self.checkpoint)
        res["候选账号"] = radar.mark_similar_accounts(res.get("候选账号") or [])
        return res

    def snapshot(self):
        if not self.done.is_set():
            return super().snapshot()
        payload = {
            "done": True,
            "phase": "done",
            "error": self.error,
            "errorCode": self.error_code,
            "nextSteps": list(self.next_steps),
            "networkChanged": self.network_changed,
            "recovery": self.recovery,
        }
        if self.result is not None:
            res = self.result
            visible_accounts, hidden_blocked = self.visible_accounts()
            payload.update({
                "keyword": res.get("关键词") or "",
                "totalReturned": int(res.get("微信返回账号数") or 0),
                "matchedCount": len(visible_accounts),
                "hiddenBlockedCount": hidden_blocked,
                "note": str(res.get("筛选说明") or ""),
                "partialNote": str(res.get("翻页提醒") or ""),
                "accounts": [
                    {
                        "username": str(acc.get("username") or ""),
                        "nickname": str(acc.get("昵称") or ""),
                        "auth": str(acc.get("认证") or ""),
                        "bio": str(acc.get("简介") or ""),
                        "avatarUrl": self.avatar_cache.url(acc["username"]),
                        "authIcon": str(acc.get("authIcon") or ""),
                        "authKind": str(acc.get("authKind") or ""),
                        "similar": bool(acc.get("相似")),
                    }
                    for acc in visible_accounts
                ],
            })
        return payload


class PoolRefreshJob(Search):
    _search_stage = "刷新对标博主作品"

    def _wait_for_wechat_and_probe(self, api, launch):
        self._wait_for_wechat_only(api, launch)

    def _run_search(self, api):
        usernames, start, end, sort_by, include_pinned, names, per_account_limit = self.parameters
        self.deadline = time.monotonic() + max(SEARCH_SECONDS, len(usernames) * 90)

        def on_progress(info):
            with self._lock:
                self.progress = dict(info)

        return radar.search_by_accounts_web(
            usernames,
            start,
            end,
            sort_by=sort_by,
            include_pinned=include_pinned,
            labels_by_username=names,
            api=api,
            checkpoint=self.checkpoint,
            finish_checkpoint=self.finishing_checkpoint,
            on_progress=on_progress,
            include_cover=True,
            per_account_limit=per_account_limit,
        )

    def snapshot(self):
        payload = super().snapshot()
        if self.done.is_set() and self.result is not None:
            payload["failedBloggers"] = [
                {
                    "username": str(item.get("username") or ""),
                    "blogger": str(item.get("博主") or ""),
                    "reason": str(item.get("原因") or ""),
                }
                for item in (self.result.get("失败博主") or [])
            ]
            payload["pinnedOutsideCount"] = int(self.result.get("置顶旧作品数") or 0)
            payload["includePinned"] = bool(self.result.get("置顶已算进来"))
        return payload


class LinkParseJob(Search):
    _search_stage = "解析链接"
    allow_blocked_works = True

    def _wait_for_wechat_and_probe(self, api, launch):
        self._wait_for_wechat_only(api, launch)

    def _run_search(self, api):
        valid_links, invalid_links, _, _ = self.parameters
        self.deadline = time.monotonic() + max(SEARCH_SECONDS, len(valid_links) * 15)

        def on_progress(info):
            with self._lock:
                self.progress = dict(info)

        return radar.parse_sph_links(
            valid_links,
            invalid_links,
            api=api,
            checkpoint=self.checkpoint,
            finish_checkpoint=self.finishing_checkpoint,
            on_progress=on_progress,
            include_cover=True,
        )

    def snapshot(self):
        payload = super().snapshot()
        if self.done.is_set():
            valid_links, invalid_links, truncated, total_valid = self.parameters
            payload["mode"] = "links"
            payload["truncated"] = bool(truncated)
            payload["totalValidLinks"] = int(total_valid)
            if self.result is not None:
                payload["failedLinks"] = list(self.result.get("失败链接") or [])
            elif self.error and self.error_code != "cancelled":
                failed = [
                    {"url": str(item.get("url") or ""), "reason": str(item.get("reason") or "认不出来")}
                    for item in (invalid_links or [])
                    if str(item.get("url") or "").strip()
                ]
                for item in valid_links or []:
                    raw_url = str(item.get("raw") or item.get("normalized") or "").strip()
                    if raw_url:
                        failed.append({"url": raw_url, "reason": "微信没连上"})
                payload["failedLinks"] = failed
        return payload


class AsrRepairJob:
    """当启动包内转文字工具缺失或损坏时，在出稿前按需补装（优先公司内网，失败回退 GitHub/PyPI，带进度与取消）。"""

    def __init__(self, owner, *, asset_base_url="", ffmpeg_only=False):
        self.id = secrets.token_urlsafe(24)
        self.owner = owner
        self.asset_base_url = str(asset_base_url or "")
        self.ffmpeg_only = bool(ffmpeg_only)
        self._lock = threading.Lock()
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.stage = "正在检查转文字工具"
        self.percent = 0
        self.detail = ""
        self.error = ""
        self.items = []
        self.report = None

    def snapshot(self):
        with self._lock:
            return {
                "id": self.id,
                "done": self.done.is_set(),
                "cancelled": self.cancelled.is_set(),
                "stage": self.stage,
                "percent": self.percent,
                "detail": self.detail,
                "error": self.error,
                "items": [dict(x) for x in self.items],
                "report": dict(self.report) if isinstance(self.report, dict) else None,
            }

    def run(self):
        try:
            st = tasks.asr_tools_status()
            missing = list(st.get("missing") or [])
            todo = []
            if any("FFmpeg" in m for m in missing):
                todo.append(("ffmpeg", "视频检查工具" if self.ffmpeg_only else "FFmpeg（音频提取）"))
            if not self.ffmpeg_only and any("SenseVoice" in m for m in missing):
                todo.append(("sensevoice", "SenseVoice 语音识别模型"))
            with self._lock:
                self.items = [{"key": k, "label": lbl, "status": "waiting", "percent": 0, "detail": "等待处理"} for k, lbl in todo]
            for idx, (key, lbl) in enumerate(todo):
                if self.cancelled.is_set():
                    raise UserError("补装已取消")
                with self._lock:
                    self.stage = f"正在补装 {lbl}（{idx + 1}/{len(todo)}）"
                    self.items[idx]["status"] = "downloading"
                    self.items[idx]["detail"] = "正在连接下载源…"

                def on_prog(info, _idx=idx):
                    pct = info.get("percent")
                    src = info.get("source") or ""
                    detail = info.get("detail") or (f"{src} · {pct}%" if src and pct is not None else src)
                    with self._lock:
                        if pct is not None:
                            self.items[_idx]["percent"] = int(pct)
                            self.percent = int((_idx * 100 + int(pct)) / max(1, len(todo)))
                        if detail:
                            self.items[_idx]["detail"] = detail
                            self.detail = detail
                        if info.get("phase") == "installing":
                            self.items[_idx]["status"] = "installing"

                if key == "ffmpeg":
                    setup_tools.install_ffmpeg_from_wheel(
                        asset_base_url=self.asset_base_url,
                        ffmpeg_assets=FFMPEG_ASSETS,
                        on_progress=on_prog,
                        cancel=self.cancelled,
                        force=True,
                    )
                else:
                    setup_tools.install_sensevoice(
                        force=True,
                        asset_base_url=self.asset_base_url,
                        asr_wheels=PLATFORM_ASR_WHEELS,
                        on_progress=on_prog,
                        cancel=self.cancelled,
                    )
                with self._lock:
                    self.items[idx]["status"] = "done"
                    self.items[idx]["percent"] = 100
                    self.items[idx]["detail"] = "已完成"
                    self.percent = int(((idx + 1) * 100) / max(1, len(todo)))

            after = tasks.asr_tools_status()
            if self.ffmpeg_only:
                ffmpeg_path = after.get("ffmpeg")
                ready_after = bool(ffmpeg_path and Path(ffmpeg_path).is_file())
                missing_after = [] if ready_after else ["视频检查工具"]
            else:
                missing_after = [str(x) for x in (after.get("missing") or [])]
                ready_after = bool(after.get("ready"))
            notice_after = "" if ready_after else f"补装后仍缺少：{'、'.join(missing_after)}"
            with self._lock:
                self.report = {
                    "ready": ready_after,
                    "missing": missing_after,
                    "notice": notice_after,
                }
                if ready_after:
                    self.stage = "视频检查工具补装完成" if self.ffmpeg_only else "转文字工具补装完成"
                    self.percent = 100
                    self.detail = "已核对就绪，可以开始下载。" if self.ffmpeg_only else "已核对就绪，可以开始出稿。"
                else:
                    self.error = notice_after
                    self.stage = "补装未完成"
        except UserError as err:
            with self._lock:
                self.error = scrub(err)
                self.stage = "补装已取消" if self.cancelled.is_set() else "补装失败"
        except Exception as err:
            with self._lock:
                self.error = f"补装转文字工具失败（{type(err).__name__}）：{scrub(err)}"
                self.stage = "补装失败"
        finally:
            self.done.set()


class Workbench:
    def __init__(self, state_dir, confirm=local_confirmation, *, asset_base_url="",
                 package_version=None, display_version=None, release_notes_root=None,
                 default_material_root=None, version_fetcher=None,
                 async_version_check=None, file_opener=None,
                 download_pause_seconds=tasks.DOWNLOAD_LOOKUP_INTERVAL, api_factory=None,
                 download_concurrency=None,
                 deepseek_model=None, deepseek_base_url=None, lan_polish_token=None,
                 deepseek_key_fetcher=None, deepseek_requester=None, directory_picker=None,
                 wechat_cache_cleaner=None, package_root=None, update_file_fetcher=None,
                 team_client_factory=None):
        self.state_dir = Path(state_dir)
        self.local_team = team.LocalTeamStore(self.state_dir)
        self.team_client_factory = team_client_factory
        self.team_upload_jobs = {}
        self.team_upload_lock = threading.Lock()
        self.avatars = AvatarCache(self.state_dir)
        self.package_root = Path(package_root) if package_root is not None else ROOT
        self.update_file_fetcher = update_file_fetcher
        self.update_job = None
        self.update_restart_requested = False
        self._remote_update_manifest = None
        self.token_file = self.state_dir / "pairings.json"
        self.state_file = self.state_dir / "state.json"
        self.personal_key_file = self.state_dir / "personal-deepseek.key"
        self.lan_polish_token_file = self.state_dir / "lan-polish.token"
        self.confirm = confirm
        self.asset_base_url = asset_base_url
        cfg = {}
        try:
            cfg = load_config()
        except (OSError, ValueError):
            cfg = {}
        if package_version is None:
            package_version = cfg.get("package_version") or ""
        self.package_version = str(package_version or "")
        if display_version is None:
            display_version = cfg.get("display_version") or ""
        self.display_version = normalize_display_version(display_version, self.package_version)
        release = latest_release(
            self.package_root if release_notes_root is None else release_notes_root,
            expected_version=self.display_version,
        )
        self.current_release_notes = list(release["notes"]) if release["version"] == self.display_version else []
        self.deepseek_model = str(deepseek_model or cfg.get("deepseek_model") or polish.DEFAULT_MODEL)
        self.deepseek_base_url = str(deepseek_base_url or cfg.get("deepseek_base_url") or polish.DEFAULT_BASE_URL)
        self._explicit_lan_polish_token = str(lan_polish_token or "").strip()
        self.deepseek_key_fetcher = deepseek_key_fetcher
        self.deepseek_requester = deepseek_requester
        self.directory_picker = directory_picker or pick_material_directory
        self.wechat_cache_cleaner = wechat_cache_cleaner or clear_wechat_web_cache
        self.default_material_root = (
            Path(default_material_root).expanduser().resolve()
            if default_material_root is not None
            else storage.default_material_dir()
        )
        self._version_fetcher = version_fetcher
        self._version_cache = None
        self._version_checked_at = 0.0
        if async_version_check is None:
            run_async = bool(self.asset_base_url and self._version_fetcher is None)
        else:
            run_async = bool(async_version_check and self.asset_base_url)
        self._version_checking = run_async
        self.file_opener = file_opener
        self.download_pause_seconds = float(download_pause_seconds)
        if download_concurrency is None:
            download_concurrency = cfg.get("download_concurrency")
        self.download_concurrency = (
            max(1, min(tasks.MAX_DOWNLOAD_CONCURRENCY, download_concurrency))
            if type(download_concurrency) is int else tasks.DEFAULT_DOWNLOAD_CONCURRENCY
        )
        self.api_factory = api_factory
        self.lock = threading.Lock()
        self.pair_request = None
        self.pair_rate = 0.0
        self.consent = {}
        self.link_consent = {}
        self.account_consent = {}
        self.pool_consent = {}
        self.jobs = {}
        self.account_jobs = {}
        self.task_offers = {}
        self.resume_offers = {}
        self.batch_jobs = {}
        self.media_tickets = {}
        self.asr_repairs = {}
        self.setup_offers = {}
        self.setups = {}
        self.closing = False
        self.check_lock = threading.Lock()
        if run_async:
            threading.Thread(target=self.check_remote_version, name="workbench-version", daemon=True).start()

    def _base_version_info(self, checking=False):
        return {
            "currentVersion": self.package_version,
            "currentDisplayVersion": self.display_version,
            "currentReleaseNotes": list(self.current_release_notes),
            "latestVersion": "",
            "latestDisplayVersion": "",
            "latestReleaseNotes": [],
            "hasUpdate": False,
            "downloadUrl": self.asset_base_url or "",
            "checking": checking,
            "updateSupported": False,
            "canUpdate": False,
            "busy": False,
            "requiresFullPackage": False,
            "downloadCount": 0,
            "downloadBytes": 0,
            "deletedCount": 0,
            "updateMessage": "",
        }

    def check_remote_version(self):
        """静默询问公司下载页当前版本；取不到时跳过，不报错、不挡使用。"""
        info = self._base_version_info()
        remote_manifest = None
        try:
            if self.asset_base_url:
                fetcher = self._version_fetcher or _default_version_fetcher
                try:
                    payload = fetcher(f"{self.asset_base_url}/api/version")
                except Exception:
                    payload = None
                if isinstance(payload, dict):
                    latest = str(payload.get("package_version") or "").strip()
                    info["latestVersion"] = latest
                    info["latestDisplayVersion"] = normalize_display_version(payload.get("display_version"), latest)
                    raw_notes = payload.get("release_notes")
                    if isinstance(raw_notes, list):
                        info["latestReleaseNotes"] = [item.strip() for item in raw_notes
                                                     if isinstance(item, str) and item.strip()]
                    info["hasUpdate"] = _is_newer_version(latest, self.package_version)
                    manifest_path = self.package_root / updater.MANIFEST_PATH
                    if info["hasUpdate"] and manifest_path.is_file() and not manifest_path.is_symlink():
                        try:
                            local_manifest = updater.read_manifest(manifest_path)
                            query = urlencode({"platform": local_manifest["platform"]})
                            remote_payload = fetcher(f"{self.asset_base_url}/api/update/manifest?{query}")
                            remote_manifest = updater.validate_manifest(remote_payload)
                            if (local_manifest["package_version"] != self.package_version
                                    or remote_manifest["package_version"] != latest):
                                raise updater.UpdateError("version_mismatch", "更新版本不一致")
                            plan = updater.plan_update(local_manifest, remote_manifest)
                            info.update({
                                "updateSupported": True,
                                "requiresFullPackage": plan["requiresFullPackage"],
                                "downloadCount": plan["downloadCount"],
                                "downloadBytes": plan["downloadBytes"],
                                "deletedCount": plan["deletedCount"],
                                "updateMessage": "这次更新要下完整包" if plan["requiresFullPackage"] else "",
                            })
                        except Exception:
                            remote_manifest = None
                            info["updateMessage"] = "连上公司 WiFi 再更新"
                    elif info["hasUpdate"]:
                        info["requiresFullPackage"] = True
                        info["updateMessage"] = "这次更新要下完整包"
        finally:
            with self.lock:
                self._version_checking = False
                self._version_cache = info
                self._version_checked_at = time.monotonic()
                self._remote_update_manifest = remote_manifest
        return self._decorated_version_info(info)

    def _update_busy_locked(self):
        if any(not job.done.is_set() for job in (
            *self.jobs.values(), *self.account_jobs.values(), *self.setups.values(),
            *self.batch_jobs.values(), *self.asr_repairs.values(),
        )):
            return True
        if any(job.result is not None and job.auto_download_limit > 0 and not job.session_cleaned
               for job in self.jobs.values()):
            return True
        if self.check_lock.locked():
            return True
        return bool(self.load_state().get("pending_recovery_warning"))

    def _decorated_version_info(self, info):
        result = dict(info)
        with self.lock:
            busy = self._update_busy_locked()
            job = self.update_job
            active_update = bool(job and not job.done.is_set())
            if active_update:
                busy = True
            result["busy"] = busy
            result["canUpdate"] = bool(
                result.get("hasUpdate") and result.get("updateSupported")
                and not result.get("requiresFullPackage") and not busy
            )
            if active_update:
                result["updateMessage"] = "正在更新，请稍等"
            elif busy:
                result["updateMessage"] = "等当前任务做完再更新"
            if job:
                result["updateProgress"] = job.snapshot()
        try:
            last = updater.read_status(self.package_root)
        except updater.UpdateError:
            last = {}
        if last.get("status") in ("failed", "recovery_failed"):
            result["lastUpdateError"] = str(last.get("error") or "更新失败，请重试")
            result["lastUpdateCode"] = str(last.get("code") or "")
        return result

    def version_info(self):
        with self.lock:
            cached = dict(self._version_cache) if self._version_cache is not None else None
            checking = self._version_checking
            if (cached is not None and self.asset_base_url and not checking and not self.closing
                    and time.monotonic() - self._version_checked_at >= 60):
                self._version_checking = True
                threading.Thread(target=self.check_remote_version, name="workbench-version", daemon=True).start()
        if cached is not None:
            return self._decorated_version_info(cached)
        if checking:
            return self._decorated_version_info(self._base_version_info(checking=True))
        if self._version_fetcher is not None and self.asset_base_url:
            return self.check_remote_version()
        return self._decorated_version_info(self._base_version_info())

    def start_update(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        if payload.get("agreed") is not True:
            raise RequestError(403, "请先确认这次更新。")
        if self._version_cache is None:
            self.check_remote_version()
        with self.lock:
            if self.closing and not self.update_job:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            if self.update_job and not self.update_job.done.is_set():
                if self.update_job.owner != owner:
                    raise RequestError(409, "另一页面正在更新，请稍等。")
                return self.update_job.snapshot()
            info = dict(self._version_cache or {})
            if info.get("requiresFullPackage"):
                raise RequestError(409, "这次更新要下完整包")
            if not self.asset_base_url or not info.get("hasUpdate") or not self._remote_update_manifest:
                raise RequestError(409, "连上公司 WiFi 再更新")
            if payload.get("version") != info.get("latestVersion"):
                raise RequestError(409, "版本已变化，请重新检查")
            if self._update_busy_locked():
                raise RequestError(409, "等当前任务做完再更新")
            self.closing = True
            job = updater.UpdateJob(
                owner, self.package_root, self._remote_update_manifest, self.asset_base_url,
                file_fetcher=self.update_file_fetcher, on_complete=self._update_complete,
            )
            self.update_job = job
        try:
            with service.runtime_lock():
                pass
        except UserError as error:
            with self.lock:
                self.update_job = None
                self.closing = False
            raise RequestError(409, "等当前任务做完再更新") from error
        threading.Thread(target=job.run, name="workbench-update", daemon=True).start()
        return job.snapshot()

    def _update_complete(self, job):
        with self.lock:
            if self.update_job is job and not job.ready and not self.update_restart_requested:
                self.closing = False

    def update_progress(self, owner, update_id):
        with self.lock:
            job = self.update_job
            if not job or job.owner != owner or job.id != update_id:
                raise RequestError(404, "找不到这次更新，请重新检查")
            return job.snapshot()

    def mark_update_restart(self):
        with self.lock:
            if self.update_restart_requested:
                return False
            if self.update_job and self.update_job.ready:
                self.update_restart_requested = True
                return True
        return False

    def _resolve_material_dir(self, state):
        saved = str((state or {}).get("material_dir") or "").strip()
        if saved:
            try:
                return storage.validate_material_dir(saved, forbidden_dirs=(self.state_dir,))
            except UserError:
                pass
        return self.default_material_root

    def material_dir(self):
        with self.lock:
            state = self.load_state()
        return self._resolve_material_dir(state)

    def material_space(self, material_root=None):
        root = Path(material_root) if material_root is not None else self.material_dir()
        existing = root
        while not existing.exists() and existing != existing.parent:
            existing = existing.parent
        free = shutil.disk_usage(existing).free
        return {"materialDir": str(root), "freeBytes": free, **self.ffmpeg_status()}

    def _check_auto_download_space(self, spec, *, material_root=None):
        free = (self.material_space(material_root) if material_root is not None else self.material_space())["freeBytes"]
        if free < spec["estimatedBytes"]:
            raise RequestError(409, "硬盘空间不够，请换位置或少下几条")
        return {**spec, "freeBytes": free}

    @staticmethod
    def ffmpeg_status():
        ffmpeg_path, _ = tasks.paths.find_tool("ffmpeg")
        ready = bool(ffmpeg_path and ffmpeg_path.is_file())
        return {
            "ready": ready,
            "missing": [] if ready else ["视频检查工具（FFmpeg）"],
        }

    def record_download_duration(self, seconds):
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            return
        if not 0 < value <= 86400:
            return
        with self.lock:
            history = self.load_state().get("download_durations") or []
            if not isinstance(history, list):
                history = []
            clean = [float(x) for x in history if isinstance(x, (int, float)) and 0 < x <= 86400]
            clean.append(value)
            self.save_state({"download_durations": clean[-20:]})

    def download_timing(self, count):
        with self.lock:
            history = self.load_state().get("download_durations") or []
        clean = [float(x) for x in history if isinstance(x, (int, float)) and 0 < x <= 86400][-20:]
        average = sum(clean) / len(clean) if clean else 10.0
        return {
            "seconds": max(1, round(self.download_estimate(count, average))),
            "downloadConcurrency": self.download_concurrency,
            "lookupInterval": self.download_pause_seconds,
            "secondsPerItem": round(average, 1),
            "historyCount": len(clean),
            "note": f"按最近 {len(clean)} 次下载平均估" if clean else "按每条约 10 秒估",
        }

    def download_estimate(self, count, seconds_per_item):
        if count <= 0:
            return 0
        groups, last_group = divmod(count - 1, self.download_concurrency)
        spacing = self.download_pause_seconds
        return seconds_per_item + groups * max(seconds_per_item, self.download_concurrency * spacing) + last_group * spacing

    @staticmethod
    def _mask_key(key):
        text = str(key or "").strip()
        if not text:
            return ""
        if len(text) <= 8:
            return "****"
        prefix = text[:3] if text.startswith("sk-") else text[:2]
        return f"{prefix}****{text[-4:]}"

    def _read_personal_deepseek_key(self):
        if not self.personal_key_file.is_file() or self.personal_key_file.is_symlink():
            return ""
        try:
            for line in self.personal_key_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    return line.strip()
        except OSError:
            return ""
        return ""

    def ai_key_status(self):
        with self.lock:
            key = self._read_personal_deepseek_key()
        return {
            "hasPersonalKey": bool(key),
            "masked": self._mask_key(key),
            "model": self.deepseek_model,
        }

    def set_personal_ai_key(self, body):
        payload = body if isinstance(body, dict) else {}
        raw = payload.get("apiKey")
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise RequestError(400, "密钥格式无效。")
        cleaned = raw.strip()
        with self.lock:
            if not cleaned:
                try:
                    self.personal_key_file.unlink()
                except FileNotFoundError:
                    pass
                return {
                    "hasPersonalKey": False,
                    "masked": "",
                    "model": self.deepseek_model,
                }
            if not cleaned.isascii() or any(ch.isspace() for ch in cleaned) or len(cleaned) < 8 or len(cleaned) > 256:
                raise RequestError(400, "请填写有效的 DeepSeek API Key（不能包含空格或中文）。")
            self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.personal_key_file.is_symlink():
                raise RequestError(403, "个人密钥路径异常，拒绝写入。")
            tmp_path = self.state_dir / f".personal-deepseek-{secrets.token_hex(6)}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            fd = os.open(tmp_path, flags, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(cleaned + "\n")
            except BaseException:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
                raise
            os.replace(tmp_path, self.personal_key_file)
            if os.name != "nt":
                try:
                    os.chmod(self.personal_key_file, 0o600)
                except OSError:
                    pass
            return {
                "hasPersonalKey": True,
                "masked": self._mask_key(cleaned),
                "model": self.deepseek_model,
            }

    def _read_lan_polish_token(self):
        if self._explicit_lan_polish_token:
            return self._explicit_lan_polish_token
        if not self.lan_polish_token_file.is_file() or self.lan_polish_token_file.is_symlink():
            return ""
        try:
            for line in self.lan_polish_token_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    return line.strip()
        except OSError:
            return ""
        return ""

    def resolve_deepseek_key(self):
        with self.lock:
            personal = self._read_personal_deepseek_key()
            lan_token = self._read_lan_polish_token()
        if personal:
            return {
                "api_key": personal,
                "model": self.deepseek_model,
                "base_url": self.deepseek_base_url,
                "source": "personal",
            }, ""
        if self.deepseek_key_fetcher is not None:
            return self.deepseek_key_fetcher()
        info, note = polish.check_lan_proxy(self.asset_base_url, lan_token)
        if not info and note in ("不在公司网络，先出原始识别稿", "本机未配置公司内网代调授权，先出原始识别稿"):
            note = "未设置 DeepSeek 密钥，先出原始识别稿（可在顶栏「DeepSeek 密钥」粘贴）"
        return info, note

    def set_material_dir(self, raw_path):
        path = storage.validate_material_dir(raw_path, forbidden_dirs=(self.state_dir,))
        with self.lock:
            self.save_state({"material_dir": str(path), "material_dir_announced": True})
        return {"materialDir": str(path), "announced": True}

    def choose_material_dir(self):
        current = self.material_dir()
        chosen = self.directory_picker(str(current))
        if not chosen or not str(chosen).strip():
            with self.lock:
                announced = bool(self.load_state().get("material_dir_announced"))
            return {
                "cancelled": True,
                "materialDir": str(current),
                "announced": announced,
            }
        updated = self.set_material_dir(chosen)
        return {"cancelled": False, **updated}

    def task_store(self, material_root=None):
        root = Path(material_root).expanduser().resolve() if material_root is not None else self.material_dir()
        return storage.TaskStore(root)

    def pool_store(self, material_root=None):
        root = Path(material_root).expanduser().resolve() if material_root is not None else self.material_dir()
        return storage.PoolStore(root)

    def block_store(self):
        return storage.BlocklistStore(self.state_dir)

    _account_list_thread_lock = threading.RLock()
    _account_lock_filename = "账号名单.lock"
    _account_transfer_filename = "账号名单转移恢复.json"

    @contextlib.contextmanager
    def _account_lists_lock(self):
        with self._account_list_thread_lock:
            with account_lock.lock(
                self.state_dir / self._account_lock_filename,
                busy_message="账号名单正在更新，请稍候重试。",
            ):
                yield

    def _account_store(self, kind, material_root=None):
        return self.pool_store(material_root) if kind == "pool" else self.block_store()

    @staticmethod
    def _account_entry(store, kind, username):
        entries = store.list_bloggers() if kind == "pool" else store.list_accounts()
        return next((item for item in entries if item["username"] == username), None)

    def _restore_account_entry(self, store, kind, entry):
        current = self._account_entry(store, kind, entry["username"])
        if current == entry:
            return
        if kind == "pool":
            store.add(
                entry["username"], entry["nickname"], auth=entry.get("auth", ""),
                note=entry.get("note", ""), added_at=entry.get("addedAt"),
            )
        else:
            store.add(
                entry["username"], entry["nickname"], avatar=entry.get("avatar", ""),
                added_at=entry.get("addedAt"), exact=True,
            )

    def _remove_account_entry(self, store, kind, username):
        if self._account_entry(store, kind, username) is not None:
            store.remove(username)

    @staticmethod
    def _account_order(store, kind):
        entries = store.list_bloggers() if kind == "pool" else store.list_accounts()
        return [item["username"] for item in entries]

    @staticmethod
    def _restore_account_order(store, order):
        if isinstance(order, list):
            store.restore_order(order)

    def _recover_account_transfer_unlocked(self):
        path = self.state_dir / self._account_transfer_filename
        if not path.is_file():
            return ""
        try:
            data = read_json(path, None)
            if not isinstance(data, dict) or data.get("版本") != 1:
                raise ValueError("恢复记录格式无效")
            source_kind = data.get("源名单")
            target_kind = "pool" if source_kind == "block" else "block" if source_kind == "pool" else ""
            if not target_kind or data.get("状态") not in ("prepared", "committed"):
                raise ValueError("恢复记录方向无效")
            username = str(data.get("账号") or "").strip()
            if not username:
                raise ValueError("恢复记录账号无效")
            material_root = storage.validate_material_dir(
                data.get("素材目录"), forbidden_dirs=(self.state_dir,),
            )
            source_original = data.get("源原记录")
            target_original = data.get("目标原记录")
            target_written = data.get("目标已写入")
            for entry in (source_original, target_original):
                if entry is not None and not isinstance(entry, dict):
                    raise ValueError("恢复原记录无效")
            source_store = self._account_store(source_kind, material_root)
            target_store = self._account_store(target_kind, material_root)
            if data["状态"] == "committed":
                if not isinstance(target_written, dict):
                    raise ValueError("恢复目标记录无效")
                if source_original is not None:
                    self._remove_account_entry(source_store, source_kind, username)
                self._restore_account_order(source_store, data.get("源完成顺序"))
                self._restore_account_entry(target_store, target_kind, target_written)
                self._restore_account_order(target_store, data.get("目标完成顺序"))
            else:
                # 先恢复源记录，再清理目标副本；即使后一步失败，账号也至少还在一处。
                if source_original is not None:
                    self._restore_account_entry(source_store, source_kind, source_original)
                self._restore_account_order(source_store, data.get("源原顺序"))
                if target_original is not None:
                    self._restore_account_entry(target_store, target_kind, target_original)
                else:
                    self._remove_account_entry(target_store, target_kind, username)
                self._restore_account_order(target_store, data.get("目标原顺序"))
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return ""
        except (OSError, UserError, ValueError, TypeError, KeyError):
            return "上次名单修改还没恢复，请重试；仍不行可重开助手。"

    @staticmethod
    def _join_account_notices(*notices):
        return "；".join(dict.fromkeys(str(item) for item in notices if item))

    def _transfer_account(self, direction, *, username, nickname, auth="", note=None):
        if not str(username or "").strip():
            raise RequestError(400, "缺少账号唯一编号，无法更新名单。")
        with self._account_lists_lock():
            recovery_notice = self._recover_account_transfer_unlocked()
            if recovery_notice:
                raise RequestError(409, recovery_notice)
            # 一次转移只解析一次实际目录；源、目标、恢复记录和返回快照都使用它。
            material_root = self.material_dir()
            source_kind = "pool" if direction == "block" else "block"
            target_kind = "block" if direction == "block" else "pool"
            source_store = self._account_store(source_kind, material_root)
            target_store = self._account_store(target_kind, material_root)
            source_original = self._account_entry(source_store, source_kind, username)
            target_original = self._account_entry(target_store, target_kind, username)
            journal = {
                "版本": 1, "状态": "prepared", "账号": username,
                "素材目录": str(material_root), "源名单": source_kind,
                "源原记录": source_original, "目标原记录": target_original,
                "源原顺序": self._account_order(source_store, source_kind),
                "目标原顺序": self._account_order(target_store, target_kind),
            }
            path = self.state_dir / self._account_transfer_filename
            try:
                atomic_write_json(path, journal)
            except (OSError, ValueError, TypeError) as err:
                raise RequestError(500, "名单还没改，恢复记录写不进去，请检查磁盘后重试。") from err
            avatar = hashlib.sha256(username.encode("utf-8")).hexdigest() if self.avatars.url(username) else ""
            try:
                # 先写目标，源记录此时仍在；目标失败不需要碰源记录。
                if direction == "block":
                    added = target_store.add(username, nickname, avatar=avatar)
                else:
                    added = target_store.add(username, nickname, auth=auth, note=note)
            except (UserError, OSError) as err:
                recovery_notice = self._recover_account_transfer_unlocked()
                detail = ("重试或重开助手会继续恢复。" if recovery_notice else "原记录保持不变。")
                raise RequestError(400 if isinstance(err, UserError) else 500, f"名单保存失败，{detail}") from err
            removed_from_source = False
            try:
                if source_original is not None:
                    removed_from_source = source_store.remove(username)
            except (UserError, OSError) as err:
                recovery_notice = self._recover_account_transfer_unlocked()
                detail = ("账号记录已保留，重试或重开助手会继续恢复。" if recovery_notice else "原记录已完整恢复。")
                raise RequestError(409, f"名单暂时没能转移，{detail}") from err
            try:
                atomic_write_json(path, dict(
                    journal, 状态="committed", 目标已写入=added,
                    源完成顺序=self._account_order(source_store, source_kind),
                    目标完成顺序=self._account_order(target_store, target_kind),
                ))
            except (OSError, ValueError, TypeError) as err:
                recovery_notice = self._recover_account_transfer_unlocked()
                detail = ("账号记录已保留，重试或重开助手会继续恢复。" if recovery_notice else "原记录已完整恢复。")
                raise RequestError(409, f"名单暂时没能确认，{detail}") from err
            notice = ""
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                notice = "名单已保存，恢复记录会在下次打开时清理。"
            return added, removed_from_source, notice, material_root

    def _blocked_accounts(self):
        return [dict(item, avatarUrl=self.avatars.url(item["username"]))
                for item in self.block_store().list_accounts()]

    def list_blocklist(self):
        with self._account_lists_lock():
            notice = self._recover_account_transfer_unlocked()
            accounts = [dict(item, avatarUrl=self.avatars.url(item["username"]))
                        for item in self.block_store().list_accounts()]
        return {"materialDir": str(self.material_dir()), "blockedAccounts": accounts, "notice": notice}

    def _pending_rollback_blocked_usernames_unlocked(self):
        try:
            data = read_json(self.state_dir / self._account_transfer_filename, None)
            if (isinstance(data, dict) and data.get("状态") == "prepared"
                    and data.get("源名单") == "block" and isinstance(data.get("源原记录"), dict)):
                username = str(data.get("账号") or "").strip()
                return {username} if username else set()
        except (OSError, ValueError, TypeError):
            pass
        return set()

    def _blocked_usernames_unlocked(self):
        """调用方必须已持有账号名单锁，一次读取正式文件和恢复状态。"""
        return self.block_store().usernames() | self._pending_rollback_blocked_usernames_unlocked()

    def blocked_usernames(self):
        """公开读取与双向转移共用同一把锁，不能让恢复或回退插在两次读取之间。"""
        with self._account_lists_lock():
            return self._blocked_usernames_unlocked()

    def _unblocked_works(self, works, blocked=None):
        """过滤掉屏蔽名单中账号的作品，保证灰卡片查看后也不会进入导出或顺便下载。"""
        if not isinstance(works, dict):
            return {}
        blocked_set = set(self.blocked_usernames() if blocked is None else blocked)
        if not blocked_set:
            return dict(works)
        return {
            wid: work for wid, work in works.items()
            if str((work or {}).get("博主username") or "").strip() not in blocked_set
        }

    def add_blocked_account(self, body):
        payload = body if isinstance(body, dict) else {}
        username = str(payload.get("username") or "").strip()
        nickname = str(payload.get("nickname") or "").strip()
        added, removed_from_pool, transfer_notice, material_root = self._transfer_account(
            "block", username=username, nickname=nickname,
        )
        bloggers, read_notice = self._pool_bloggers_with_notice(material_root)
        return {
            "added": added, "removedFromPool": removed_from_pool,
            "bloggers": bloggers, "blockedAccounts": self._blocked_accounts(),
            "notice": self._join_account_notices(transfer_notice, read_notice),
        }

    def remove_blocked_account(self, body):
        payload = body if isinstance(body, dict) else {}
        username = str(payload.get("username") or "").strip()
        with self._account_lists_lock():
            notice = self._recover_account_transfer_unlocked()
            if notice:
                raise RequestError(409, notice)
            block_store = self.block_store()
            try:
                if self._account_entry(block_store, "block", username) is None:
                    # 旧卡片不能碰另一页已经移入博主池的新记录和新备注。
                    removed = False
                else:
                    material_root = self.material_dir()
                    pool_store = self.pool_store(material_root)
                    # 真正重叠的旧数据仍先按屏蔽优先清掉池记录。
                    self._remove_account_entry(pool_store, "pool", username)
                    removed = block_store.remove(username)
                accounts = [dict(item, avatarUrl=self.avatars.url(item["username"]))
                            for item in block_store.list_accounts()]
            except (UserError, OSError) as err:
                raise RequestError(400 if isinstance(err, UserError) else 500, scrub(err)) from err
        return {"removed": removed, "blockedAccounts": accounts, "notice": ""}

    def list_pool(self):
        material_root = self.material_dir()
        bloggers, notice = self._pool_bloggers_with_notice(material_root)
        return {"materialDir": str(material_root), "bloggers": bloggers, "notice": notice}

    def _pool_bloggers_with_notice(self, material_root=None):
        store = self.pool_store(material_root)
        notices = []
        with self._account_lists_lock():
            notices.append(self._recover_account_transfer_unlocked())
        pool_snapshot = store.list_bloggers()
        blocked_snapshot = self.blocked_usernames()
        if not notices[0]:
            for item in pool_snapshot:
                username = item["username"]
                if username not in blocked_snapshot:
                    continue
                with self._account_lists_lock():
                    # 初次快照可能已过期；只有记录没变且仍被屏蔽时才删除。
                    current = self._account_entry(store, "pool", username)
                    if current == item and username in self._blocked_usernames_unlocked():
                        try:
                            store.remove(username)
                        except (UserError, OSError):
                            notices.append("旧重叠账号还没写回，已先隐藏；其他博主可正常使用。")
                            break
        with self._account_lists_lock():
            notices.append(self._recover_account_transfer_unlocked())
            current_items = store.list_bloggers()
            current_blocked = self._blocked_usernames_unlocked()
        visible = [item for item in current_items if item["username"] not in current_blocked]
        bloggers = [dict(item, avatarUrl=self.avatars.url(item["username"])) for item in visible]
        return bloggers, self._join_account_notices(*notices)

    def _pool_bloggers(self):
        return self._pool_bloggers_with_notice()[0]

    def add_pool_blogger(self, body):
        payload = body if isinstance(body, dict) else {}
        username = str(payload.get("username") or "").strip()
        nickname = str(payload.get("nickname") or "").strip()
        auth = str(payload.get("auth") or "").strip()
        note = payload.get("note")
        if note is not None and not isinstance(note, str):
            raise RequestError(400, "备注必须是文字。")
        added, removed_from_blocklist, transfer_notice, material_root = self._transfer_account(
            "pool", username=username, nickname=nickname, auth=auth, note=note,
        )
        bloggers, read_notice = self._pool_bloggers_with_notice(material_root)
        return {
            "added": added, "removedFromBlocklist": removed_from_blocklist,
            "bloggers": bloggers, "blockedAccounts": self._blocked_accounts(),
            "notice": self._join_account_notices(transfer_notice, read_notice),
        }

    def remove_pool_blogger(self, body):
        payload = body if isinstance(body, dict) else {}
        username = str(payload.get("username") or "").strip()
        with self._account_lists_lock():
            notice = self._recover_account_transfer_unlocked()
            if notice:
                raise RequestError(409, notice)
            try:
                removed = self.pool_store().remove(username)
            except (UserError, OSError) as err:
                raise RequestError(400 if isinstance(err, UserError) else 500, scrub(err)) from err
        bloggers, read_notice = self._pool_bloggers_with_notice()
        return {"removed": removed, "bloggers": bloggers, "notice": read_notice}

    def update_pool_note(self, body):
        payload = body if isinstance(body, dict) else {}
        username = str(payload.get("username") or "").strip()
        note = payload.get("note")
        if note is None:
            note = ""
        if not isinstance(note, str):
            raise RequestError(400, "备注必须是文字。")
        with self._account_lists_lock():
            notice = self._recover_account_transfer_unlocked()
            if notice:
                raise RequestError(409, notice)
            try:
                updated = self.pool_store().update_note(username, note)
            except (UserError, OSError) as err:
                status = 404 if isinstance(err, UserError) else 500
                raise RequestError(status, scrub(err)) from err
        bloggers, read_notice = self._pool_bloggers_with_notice()
        return {"updated": updated, "bloggers": bloggers, "notice": read_notice}

    def ensure_job_materialized(self, owner, job_id, *, material_root=None):
        """只搜索、只导表时不落盘；首次对某次搜索结果点下载或出稿时落盘成技能兼容的雷达文件夹。"""
        job = self.job(owner, job_id)
        if not job.done.is_set() or job.result is None:
            raise RequestError(409, "请等搜索完成后再继续。")
        with job.materialize_lock:
            current_root = (
                Path(material_root).expanduser().resolve()
                if material_root is not None
                else self.material_dir()
            )
            root_key = str(current_root)
            existing = None
            cached_path = job.radar_folders.get(root_key)
            if not cached_path and job.radar_folder:
                cached_path = job.radar_folder
            if cached_path:
                try:
                    existing = storage.ensure_inside_material_root(
                        current_root, cached_path, forbid_symlink=True,
                    )
                except UserError:
                    existing = None
            if (existing is not None
                    and storage.ensure_inside_material_root(
                        current_root, existing / radar.RADAR_RESULT_NAME,
                    ).is_file()
                    and manifest.Manifest.exists(existing)):
                with job._lock:
                    job.radar_folder = str(existing)
                    job.radar_folders[root_key] = str(existing)
                return existing

            def record_folder(chosen_path):
                with job._lock:
                    job.radar_folder = str(chosen_path)
                    job.radar_folders[root_key] = str(chosen_path)

            visible_result, _ = job.visible_result()
            res = radar.materialize_radar_folder(
                current_root,
                visible_result,
                existing_folder=existing,
                on_folder_chosen=record_folder,
            )
            record_folder(res["folder"])
            return res["folder"]

    def prepare_job_context(self, owner, job_id):
        """一次任务开始时锁定同一个素材根目录，保证雷达落盘和任务记录写入始终一致。"""
        root = self.material_dir()
        folder = self.ensure_job_materialized(owner, job_id, material_root=root)
        return {
            "material_root": root,
            "radar_folder": folder,
            "rel_folder": storage.to_material_rel(root, folder),
            "task_store": self.task_store(material_root=root),
        }

    def load_state(self):
        data = read_json(self.state_file, {}) or {}
        return data if isinstance(data, dict) else {}

    def save_state(self, updates):
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        current = self.load_state()
        current.update(updates)
        atomic_write_json(self.state_file, current)
        return current

    def needs_wechat_restart(self):
        with self.lock:
            state = self.load_state()
        if not state.get("wechat_connected_ever"):
            return True
        if state.get("last_script_version") != service.bundled_script_version():
            return True
        return False

    def mark_wechat_connected(self):
        with self.lock:
            self.save_state({
                "wechat_connected_ever": True,
                "last_script_version": service.bundled_script_version(),
            })

    def mark_script_changed(self):
        with self.lock:
            self.save_state({"last_script_version": ""})

    def record_recovery_status(self, ok, warning=""):
        with self.lock:
            self.save_state({
                "pending_recovery_warning": "" if ok else str(warning or "上网设置恢复未完成，请立即检查。"),
                "pending_recovery_at": "" if ok else service.now().isoformat(),
            })
            if ok:
                for batch in self.batch_jobs.values():
                    if batch.done.is_set():
                        batch.recovery_failed = False

    def _recovery_verified_clean(self, warning_at, report):
        if report.get("error") or not warning_at:
            return False
        notice = str(report.get("notice") or "").strip()
        if notice and notice != _PENDING_BACKUP_NOTICE:
            return False
        backup = service.backup_state() or {}
        if not backup:
            return False
        if service.port_open(service.PROXY_PORT):
            return False
        try:
            current = service.network.snapshot()
            if service.network.points_to_us(current):
                return False
        except UserError:
            return False
        status = backup.get("状态")
        if status == "已恢复":
            return _iso_after(backup.get("恢复时间"), warning_at)
        if status == "待恢复":
            if backup.get("备份时已指向采集代理"):
                return True
            saved = backup.get("设置")
            return bool(isinstance(saved, dict) and saved and service.network.same(saved, current))
        return False

    def tokens(self):
        if not self.token_file.exists():
            return {}
        return json.loads(self.token_file.read_text(encoding="utf-8"))

    def save_tokens(self, tokens):
        self.token_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write_json(self.token_file, tokens)

    def authenticate(self, origin, token):
        digest = hashed(token) if token else ""
        with self.lock:
            if digest and self.tokens().get(digest) == origin:
                return digest
        raise RequestError(401, "请先在本机确认配对。")

    def request_pair(self, origin):
        with self.lock:
            now_mono = time.monotonic()
            if (self.pair_request and self.pair_request["expires"] >= now_mono) or self.pair_rate > now_mono:
                raise RequestError(409, "请先完成本机弹窗上的配对，或稍后重试。")
            code = f"{secrets.randbelow(100_000_000):08d}"
            attempt = {"origin": origin, "code": code, "approved": False, "expires": now_mono + 90, "tries": 0}
            self.pair_rate = now_mono + 3
            self.pair_request = attempt
        approved = self.confirm(origin, code)
        with self.lock:
            if self.pair_request is attempt and approved:
                attempt["approved"] = True
                return {"approved": True}
            if self.pair_request is attempt:
                self.pair_request = None
            raise RequestError(403, "本机没有确认配对。")

    def pair(self, origin, code):
        with self.lock:
            attempt = self.pair_request
            if (not attempt or not attempt["approved"] or attempt["origin"] != origin
                    or time.monotonic() > attempt["expires"]):
                raise RequestError(403, "配对口令已失效，请重新获取。")
            if not isinstance(code, str) or not code.isascii() or not secrets.compare_digest(attempt["code"], code):
                attempt["tries"] += 1
                if attempt["tries"] >= 5:
                    self.pair_request = None
                raise RequestError(403, "配对口令不正确，请核对后重试。")
            tokens = self.tokens()
            token = secrets.token_urlsafe(32)
            tokens[hashed(token)] = origin
            self.save_tokens(tokens)
            self.pair_request = None
            return {"token": token}

    def revoke(self, owner):
        with self.lock:
            tokens = self.tokens()
            tokens.pop(owner, None)
            self.save_tokens(tokens)
            for job in self.jobs.values():
                if job.owner == owner:
                    job.cancelled.set()
            for job in self.account_jobs.values():
                if job.owner == owner:
                    job.cancelled.set()
            self.consent.pop(owner, None)
            self.account_consent.pop(owner, None)
            self.pool_consent.pop(owner, None)
            self.task_offers.pop(owner, None)
            self.resume_offers.pop(owner, None)
            self.setup_offers.pop(owner, None)
            for key, value in list(self.media_tickets.items()):
                if value["owner"] == owner:
                    self.media_tickets.pop(key, None)
            for batch in self.batch_jobs.values():
                if batch.owner == owner:
                    batch.cancelled.set()
            if owner in self.setups:
                self.setups[owner].cancelled.set()
        return {"revoked": True}

    def setup_running(self):
        return any(not job.done.is_set() for job in self.setups.values())

    def status(self, owner):
        with self.lock:
            if owner in self.setups:
                return {"setup": self.setups[owner].snapshot()}
            if self.setup_running():
                raise RequestError(409, "这台电脑正在安装工具，请稍后再检查。")
        if not self.check_lock.acquire(blocking=False):
            raise RequestError(409, "正在检查本机工具，请稍后重试。")
        try:
            report = check_environment()
        finally:
            self.check_lock.release()
        version_info = self.version_info()
        download_timing = self.download_timing(1)
        with self.lock:
            if owner in self.setups:
                return {"setup": self.setups[owner].snapshot()}
            self.setup_offers.pop(owner, None)
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())
            warning = state.get("pending_recovery_warning") or ""
            warning_at = state.get("pending_recovery_at") or ""
            notice = report.get("notice") or ""
            if warning:
                if self._recovery_verified_clean(warning_at, report):
                    self.save_state({"pending_recovery_warning": "", "pending_recovery_at": ""})
                    warning = ""
                    if notice.strip() == _PENDING_BACKUP_NOTICE:
                        notice = ""
                    for batch in self.batch_jobs.values():
                        if batch.done.is_set():
                            batch.recovery_failed = False
                else:
                    notice = f"{warning} {notice}".strip()
            report = {
                **report,
                "notice": notice,
                "recoveryWarning": warning,
                "wechatConnectedEver": bool(state.get("wechat_connected_ever")),
                "needsWechatRestart": needs_restart,
                "packageVersion": self.package_version,
                "versionInfo": version_info,
                "downloadTiming": download_timing,
                "materialDir": str(self._resolve_material_dir(state)),
                "materialDirAnnounced": bool(state.get("material_dir_announced")),
            }
            if report.get("missing"):
                ticket = secrets.token_urlsafe(24)
                self.setup_offers[owner] = ticket, tuple(report["missing"]), time.monotonic() + 600
                report["setupTicket"] = ticket
            return report

    def start_setup(self, owner, body):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.setup_offers.get(owner)
            if (not offer or body.get("ticket") != offer[0] or body.get("agreed") is not True
                    or time.monotonic() >= offer[2]):
                raise RequestError(403, "请先在网页上确认要安装的项目并同意安装。")
            if owner in self.setups or self.setup_running() or any(not job.done.is_set() for job in self.jobs.values()):
                raise RequestError(409, "这台电脑正在搜索或安装，请等当前操作结束。")
            self.setup_offers.pop(owner)
            job = self.setups[owner] = Setup(
                offer[1],
                asset_base_url=self.asset_base_url,
                on_script_changed=self.mark_script_changed,
            )
            threading.Thread(target=job.run, name="workbench-setup", daemon=True).start()
            return job.snapshot()

    def setup_status(self, owner, body, *, dismiss=False):
        with self.lock:
            job = self.setups.get(owner)
            if not job or job.id != body.get("id"):
                raise RequestError(404, "找不到这次安装，请重新检查。")
            if dismiss:
                if not job.done.is_set():
                    raise RequestError(409, "请等安装完成。")
                self.setups.pop(owner)
                return {"dismissed": True}
            return job.snapshot()

    def offer_consent(self, owner, body):
        parameters = search_parameters(body)
        auto_spec = auto_download_parameters(body, parameters[3])
        ticket = secrets.token_urlsafe(24)
        with self.lock:
            self.consent[owner] = ticket, parameters, time.monotonic() + 120, auto_spec
        result = {"ticket": ticket}
        if auto_spec:
            result["autoDownload"] = auto_spec
        return result

    def _finish_auto_download(self, job, reason):
        with job.session_cleanup_lock:
            if job.session_cleaned or (job.auto_download_decision == "yes" and reason != "batch_failed"):
                return
            with job._lock:
                if job.auto_download_decision != "yes":
                    job.auto_download_decision = reason
                job.auto_download_close_reason = reason
                job.auto_download_pending = False
                job.phase = "restoring"
                job.stage = "恢复并核对上网设置"
            try:
                if job.network_changed or job.downloader_pid is not None:
                    with service.runtime_lock(wait=True):
                        outcome = service.stop_verified()
                    if outcome["全部正常"]:
                        job.recovery = "已结束连接并核对上网设置。"
                        if job.on_recovery_status:
                            job.on_recovery_status(True, "")
                    else:
                        job.recovery = tasks.recovery_failure_message(outcome)
                        job.auto_download_error = job.recovery
                        if job.on_recovery_status:
                            job.on_recovery_status(bool(outcome.get("上网设置已核对")), job.recovery)
            finally:
                with job._lock:
                    job.downloader_pid = None
                    job.session_cleaned = True
                    job.phase = "done"

    def _watch_auto_download(self, job):
        while not job.session_cleaned:
            with job.session_cleanup_lock:
                if job.session_cleaned:
                    return
                with job._lock:
                    decision = job.auto_download_decision
                    now = time.monotonic()
                    expired = bool(not decision and now >= job.auto_download_decision_deadline)
                    disconnected = now > job.lease
                    batch = job.auto_download_batch
                if decision == "yes" and batch is not None:
                    job._sync_auto_download_batch()
                    if batch.done.is_set() and not job.session_cleaned:
                        self._finish_auto_download(job, "batch_failed")
                elif job.cancelled.is_set():
                    self._finish_auto_download(job, "cancel")
                elif job.resumed_from_sleep():
                    self._finish_auto_download(job, "sleep")
                elif job.downloader_pid and not service.pid_alive(job.downloader_pid):
                    self._finish_auto_download(job, "downloader_exited")
                elif expired or decision == "timeout":
                    self._finish_auto_download(job, "timeout")
                elif disconnected:
                    self._finish_auto_download(job, "closed")
            time.sleep(0.1)

    def _run_search_job(self, job, auto_spec=None):
        job.on_auto_download_timeout = lambda: self._finish_auto_download(job, "timeout")
        if auto_spec:
            job.auto_download_limit = auto_spec["count"]
            job.auto_download_pending = True
        job.run()
        if not auto_spec:
            return
        if job.result is None or job.error or job.page_disconnected:
            with job._lock:
                job.auto_download_pending = False
            return
        try:
            visible_result, _ = job.visible_result()
            eligible_works = self._unblocked_works(visible_result.get("作品") or {})
            count = len(eligible_works)
            timing = self.download_timing(count)
            with job._lock:
                job.auto_download_limit = count
                job.auto_download_seconds = timing["seconds"]
                job.auto_download_seconds_per_item = timing["secondsPerItem"]
                job.auto_download_concurrency = timing["downloadConcurrency"]
                job.auto_download_lookup_interval = timing["lookupInterval"]
                job.auto_download_history_count = timing["historyCount"]
                job.auto_download_time_note = timing["note"]
                job.auto_download_decision_deadline = time.monotonic() + AUTO_DOWNLOAD_CONFIRM_SECONDS
                job.auto_download_pending = False
            if not count:
                self._finish_auto_download(job, "no")
                return
            if time.monotonic() > job.lease:
                job.page_disconnected = True
                self._finish_auto_download(job, "closed")
                return
            threading.Thread(
                target=self._watch_auto_download, args=(job,), name="workbench-download-decision", daemon=True,
            ).start()
        except Exception:
            self._finish_auto_download(job, "error")
            job.auto_download_error = job.auto_download_error or "下载准备失败，请重新搜索。"

    def decide_auto_download(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        job = self.job(owner, payload.get("id"))
        if not job.done.is_set() or job.result is None or job.error:
            raise RequestError(409, "请等搜索完成后再选择。")
        if payload.get("download") is not True:
            reason = str(payload.get("reason") or "no")
            if reason not in ("no", "timeout", "cancel", "closed"):
                reason = "no"
            self._finish_auto_download(job, reason)
            return job.snapshot()
        with job.session_cleanup_lock:
            return self._start_auto_download(owner, job, payload)

    def _start_auto_download(self, owner, job, payload):
        if job.auto_download_decision == "yes" and job.auto_download_batch_id:
            return {"batchId": job.auto_download_batch_id, "radarFolder": job.auto_download_radar_folder}
        if job.cancelled.is_set() or job.resumed_from_sleep() or time.monotonic() > job.lease:
            self._finish_auto_download(job, "closed")
            raise RequestError(409, job.recovery or "这次下载选择已结束，请重新搜索。")
        if job.downloader_pid and not service.pid_alive(job.downloader_pid):
            self._finish_auto_download(job, "downloader_exited")
            raise RequestError(409, job.recovery or "下载器已退出，请重新搜索。")
        with job._lock:
            if (job.session_cleaned or job.auto_download_limit <= 0
                    or not job.auto_download_decision_deadline
                    or job.auto_download_decision not in ("", "repairing")):
                raise RequestError(409, "这次下载选择已结束，请重新搜索。")
            if not job.auto_download_decision and time.monotonic() >= job.auto_download_decision_deadline:
                job.auto_download_decision = "timeout"
        if job.auto_download_decision == "timeout":
            self._finish_auto_download(job, "timeout")
            raise RequestError(409, job.recovery or "已等待 3 分钟，本次按只看数据处理。")
        ids = payload.get("ids")
        visible_result, _ = job.visible_result()
        works = visible_result.get("作品") or {}
        if (not isinstance(ids, list) or len(ids) != len(works)
                or any(not isinstance(wid, str) for wid in ids)
                or set(ids) != set(works)):
            raise RequestError(400, "下载顺序已变化，请重新搜索。")
        count = payload.get("count")
        if type(count) is not int or not 1 <= count <= len(ids):
            raise RequestError(400, "请检查下载条数。")
        eligible_works = self._unblocked_works(works)
        unblocked_ids = [wid for wid in ids if wid in eligible_works]
        if not unblocked_ids:
            self._finish_auto_download(job, "no")
            raise RequestError(409, "已屏蔽账号的作品不会顺便下载。")
        selected_ids = unblocked_ids[:count]
        make_script = payload.get("makeScript") is True
        try:
            self._check_auto_download_space({
                "count": len(selected_ids), "estimatedBytes": len(selected_ids) * AUTO_DOWNLOAD_ESTIMATE_BYTES,
            })
            if not self.ffmpeg_status()["ready"]:
                with job._lock:
                    job.auto_download_decision = "repairing"
                    job.lease = time.monotonic() + LEASE_SECONDS
                return {
                    "needsFfmpegRepair": True,
                    "asrMissing": ["视频检查工具（FFmpeg）"],
                    "id": job.id,
                }
            plan = self.plan_tasks(owner, {
                "jobId": job.id, "ids": selected_ids, "quality": "standard",
                "mode": "script" if make_script else "video",
                "draftLang": "mandarin" if make_script else "none",
            })
            if make_script and plan["asrReady"] is False:
                with job._lock:
                    job.auto_download_decision = "repairing"
                    job.lease = time.monotonic() + LEASE_SECONDS
                return {"id": job.id, "needsAsrRepair": True, "asrMissing": plan["asrMissing"]}
            started = self.start_tasks(
                owner, {"ticket": plan["ticket"], "agreed": True},
                auto_job=job, auto_candidates=(ids, count),
            )
            if started.get("needsFfmpegRepair"):
                with job._lock:
                    job.auto_download_decision = "repairing"
                    job.lease = time.monotonic() + LEASE_SECONDS
                return {"id": job.id, **started}
        except RequestError as error:
            if error.status == 409 and "已屏蔽账号" in str(error):
                self._finish_auto_download(job, "no")
            else:
                self._finish_auto_download(job, "error")
            raise
        except Exception:
            self._finish_auto_download(job, "error")
            raise
        with job._lock:
            job.auto_download_decision = "yes"
            job.auto_download_batch_id = started["batchId"]
            job.auto_download_radar_folder = started["radarFolder"]
            job.auto_download_batch = self.batch_jobs[started["batchId"]]
        return started

    def start_search(self, owner, body):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.consent.get(owner)
            if (not offer or offer[0] != body.get("ticket") or body.get("agreed") is not True
                    or time.monotonic() >= offer[2]):
                raise RequestError(403, "请先在网页弹窗同意本次搜索临时调整上网设置。")
            self.consent.pop(owner)
            if self.setup_running():
                raise RequestError(409, "这台电脑正在安装工具，装好后再搜索。")
            if self._active_network_job_exists():
                raise RequestError(409, "本机正在执行搜索、安装或下载任务，请等当前操作结束。")
            while len(self.jobs) >= 12:
                self.jobs.pop(next(iter(self.jobs)))
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())
            job = Search(
                owner, offer[1],
                needs_wechat_restart=needs_restart,
                on_connected=self.mark_wechat_connected,
                on_recovery_status=self.record_recovery_status,
                api_factory=self.api_factory,
                blocked_usernames=self.blocked_usernames,
            )
            auto_spec = offer[3] if len(offer) > 3 else None
            if auto_spec:
                job.auto_download_limit = auto_spec["count"]
                job.auto_download_pending = True
            self.jobs[job.id] = job
            threading.Thread(
                target=self._run_search_job, args=(job, auto_spec), name="workbench-search", daemon=True,
            ).start()
            return {"id": job.id, "needsWechatRestart": needs_restart}

    def offer_link_parse(self, owner, body):
        parameters = link_parse_parameters(body)
        ticket = secrets.token_urlsafe(24)
        with self.lock:
            self.link_consent[owner] = ticket, parameters, time.monotonic() + 120
        return {
            "ticket": ticket,
            "validCount": len(parameters[0]),
            "invalidCount": len(parameters[1]),
            "truncated": parameters[2],
            "totalValid": parameters[3],
        }

    def start_link_parse(self, owner, body):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.link_consent.get(owner)
            if (not offer or offer[0] != body.get("ticket") or body.get("agreed") is not True
                    or time.monotonic() >= offer[2]):
                raise RequestError(403, "请先在网页弹窗同意本次解析链接临时调整上网设置。")
            self.link_consent.pop(owner)
            if self.setup_running():
                raise RequestError(409, "这台电脑正在安装工具，装好后再解析。")
            if self._active_network_job_exists():
                raise RequestError(409, "本机正在执行搜索、安装或下载任务，请等当前操作结束。")
            while len(self.jobs) >= 12:
                self.jobs.pop(next(iter(self.jobs)))
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())
            job = LinkParseJob(
                owner, offer[1],
                needs_wechat_restart=needs_restart,
                on_connected=self.mark_wechat_connected,
                on_recovery_status=self.record_recovery_status,
                api_factory=self.api_factory,
                blocked_usernames=None,
            )
            self.jobs[job.id] = job
            threading.Thread(target=job.run, name="workbench-link-parse", daemon=True).start()
            return {"id": job.id, "needsWechatRestart": needs_restart}

    def offer_account_search(self, owner, body):
        parameters = account_search_parameters(body)
        ticket = secrets.token_urlsafe(24)
        with self.lock:
            self.account_consent[owner] = ticket, parameters, time.monotonic() + 120
        return {"ticket": ticket}

    def start_account_search(self, owner, body):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.account_consent.get(owner)
            if (not offer or offer[0] != body.get("ticket") or body.get("agreed") is not True
                    or time.monotonic() >= offer[2]):
                raise RequestError(403, "请先在网页弹窗同意本次搜博主临时调整上网设置。")
            self.account_consent.pop(owner)
            if self.setup_running():
                raise RequestError(409, "这台电脑正在安装工具，装好后再搜索。")
            if self._active_network_job_exists():
                raise RequestError(409, "本机正在执行搜索、安装或下载任务，请等当前操作结束。")
            while len(self.account_jobs) >= 12:
                self.account_jobs.pop(next(iter(self.account_jobs)))
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())
            job = AccountSearchJob(
                owner, offer[1],
                avatar_cache=self.avatars,
                needs_wechat_restart=needs_restart,
                on_connected=self.mark_wechat_connected,
                on_recovery_status=self.record_recovery_status,
                api_factory=self.api_factory,
                blocked_usernames=self.blocked_usernames,
            )
            self.account_jobs[job.id] = job
            threading.Thread(target=job.run, name="workbench-account-search", daemon=True).start()
            return {"id": job.id, "needsWechatRestart": needs_restart}

    def account_job(self, owner, job_id):
        with self.lock:
            job = self.account_jobs.get(job_id) if isinstance(job_id, str) else None
            if not job or job.owner != owner:
                raise RequestError(404, "找不到这次搜博主任务，请重新搜索。")
            return job

    def _pool_bloggers_snapshot_unlocked(self, material_root=None):
        """调用方必须持有名单锁，供最终确认和任务接收读取同一份状态。"""
        notice = self._recover_account_transfer_unlocked()
        store = self.pool_store(material_root)
        blocked = self._blocked_usernames_unlocked()
        visible = [item for item in store.list_bloggers() if item["username"] not in blocked]
        bloggers = [dict(item, avatarUrl=self.avatars.url(item["username"])) for item in visible]
        return bloggers, notice

    def _current_pool_refresh_parameters(self, parameters, *, source, pool_items, read_notice="", blocked=None):
        current = {item["username"]: item for item in pool_items}
        requested = parameters[0]
        blocked = self.blocked_usernames() if blocked is None else blocked
        if source == "pool":
            usernames = [username for username in requested if username in current and username not in blocked]
        elif source == "search":
            usernames = [username for username in requested if username not in blocked]
        elif source == "search_card":
            if len(requested) != 1:
                raise RequestError(400, "拉取来源无效，请重新选择博主。")
            usernames = list(requested)
        else:
            raise RequestError(400, "拉取来源无效，请重新选择博主。")
        removed = [username for username in requested if username not in usernames]
        names = dict(parameters[5])
        for username in usernames:
            if username in current:
                names[username] = current[username]["nickname"]
        updated = (
            usernames, parameters[1], parameters[2], parameters[3], parameters[4],
            names, parameters[6],
        )
        return updated, removed, pool_items, read_notice

    @staticmethod
    def _pool_refresh_notice(removed, kept, read_notice="", source="pool"):
        notices = []
        if removed:
            reason = "已不在当前博主池" if source == "pool" else "已被屏蔽"
            notices.append(f"{len(removed)} 位账号{reason}，本次只拉其余 {len(kept)} 位。")
        if read_notice:
            notices.append(read_notice)
        return "；".join(notices)

    @staticmethod
    def _pool_refresh_empty_message(source, starting=False):
        reason = "已被屏蔽" if source == "search" else "已不在当前博主池"
        suffix = "，本次没有开始拉取" if starting else ""
        return f"所选账号{reason}，请重新选择正常博主{suffix}。"

    def offer_pool_refresh(self, owner, body):
        source = str((body or {}).get("source") or "pool")
        if source not in ("pool", "search", "search_card"):
            raise RequestError(400, "拉取来源无效，请重新选择博主。")
        material_root = self.material_dir()
        pool_items, read_notice = self._pool_bloggers_with_notice(material_root)
        from_pool = source == "pool"
        parsed = pool_refresh_parameters(
            body,
            default_usernames=[item["username"] for item in pool_items] if from_pool else None,
            default_names={item["username"]: item["nickname"] for item in pool_items} if from_pool else None,
        )
        parameters, removed, pool_items, read_notice = self._current_pool_refresh_parameters(
            parsed, source=source, pool_items=pool_items, read_notice=read_notice,
        )
        if not parameters[0]:
            raise RequestError(409, self._pool_refresh_empty_message(source))
        blocked = self.blocked_usernames()
        auto_spec = None if (source == "search_card" and parameters[0][0] in blocked) else auto_download_parameters(body, 50)
        ticket = secrets.token_urlsafe(24)
        with self.lock:
            self.pool_consent[owner] = ticket, parameters, time.monotonic() + 120, auto_spec, source
        result = {
            "ticket": ticket, "bloggerCount": len(parameters[0]), "source": source,
            "usernames": parameters[0], "names": parameters[5], "bloggers": pool_items,
            "notice": self._pool_refresh_notice(removed, parameters[0], read_notice, source),
        }
        if auto_spec:
            result["autoDownload"] = auto_spec
        return result

    def start_pool_refresh(self, owner, body):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.pool_consent.get(owner)
            if (not offer or offer[0] != body.get("ticket") or body.get("agreed") is not True
                    or time.monotonic() >= offer[2]):
                raise RequestError(403, "请先在网页弹窗同意本次拉取博主作品临时调整上网设置。")
        source = offer[4] if len(offer) > 4 else "pool"
        # 锁外预检让另一页可以先完成屏蔽；下面的锁内终检会重新读取，不能使用这里的旧人选。
        preview_items, preview_notice = self._pool_bloggers_with_notice()
        preview, _, _, _ = self._current_pool_refresh_parameters(
            offer[1], source=source, pool_items=preview_items, read_notice=preview_notice,
        )
        if not preview[0]:
            with self.lock:
                if self.pool_consent.get(owner) is offer:
                    self.pool_consent.pop(owner)
            raise RequestError(409, self._pool_refresh_empty_message(source, starting=True))
        # 最终名单读取、确认单复核和任务接收是一个临界区，屏蔽写入不能插在中间。
        with self._account_lists_lock():
            pool_items, read_notice = self._pool_bloggers_snapshot_unlocked()
            current_blocked = self._blocked_usernames_unlocked()
            parameters, removed, pool_items, read_notice = self._current_pool_refresh_parameters(
                offer[1], source=source, pool_items=pool_items, read_notice=read_notice,
                blocked=current_blocked,
            )
            if not parameters[0]:
                with self.lock:
                    if self.pool_consent.get(owner) is offer:
                        self.pool_consent.pop(owner)
                raise RequestError(409, self._pool_refresh_empty_message(source, starting=True))
            with self.lock:
                if self.closing:
                    raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
                current_offer = self.pool_consent.get(owner)
                if (current_offer is not offer or offer[0] != body.get("ticket")
                        or time.monotonic() >= offer[2]):
                    raise RequestError(403, "这次拉取确认已变化，请重新选择博主。")
                self.pool_consent.pop(owner)
                if self.setup_running():
                    raise RequestError(409, "这台电脑正在安装工具，装好后再刷新。")
                if self._active_network_job_exists():
                    raise RequestError(409, "本机正在执行搜索、安装或下载任务，请等当前操作结束。")
                while len(self.jobs) >= 12:
                    self.jobs.pop(next(iter(self.jobs)))
                state = self.load_state()
                needs_restart = (not state.get("wechat_connected_ever")
                                 or state.get("last_script_version") != service.bundled_script_version())
                job = PoolRefreshJob(
                    owner, parameters,
                    needs_wechat_restart=needs_restart,
                    on_connected=self.mark_wechat_connected,
                    on_recovery_status=self.record_recovery_status,
                    api_factory=self.api_factory,
                )
                auto_spec = offer[3] if len(offer) > 3 else None
                if source == "search_card" and parameters[0][0] in current_blocked:
                    auto_spec = None
                if auto_spec:
                    job.auto_download_limit = auto_spec["count"]
                    job.auto_download_pending = True
                self.jobs[job.id] = job
                threading.Thread(
                    target=self._run_search_job, args=(job, auto_spec), name="workbench-pool-refresh", daemon=True,
                ).start()
                return {
                    "id": job.id, "needsWechatRestart": needs_restart, "source": source,
                    "usernames": parameters[0], "names": parameters[5],
                    "notice": self._pool_refresh_notice(removed, parameters[0], read_notice, source),
                }

    def job(self, owner, job_id):
        with self.lock:
            job = self.jobs.get(job_id) if isinstance(job_id, str) else None
            if not job or job.owner != owner:
                raise RequestError(404, "找不到这批搜索结果，请重新搜索。")
            return job

    def restart_wechat(self, owner, body):
        jid = body.get("id") if isinstance(body, dict) else None
        try:
            job = self.job(owner, jid)
        except RequestError:
            job = self.account_job(owner, jid)
        if not job.restart_lock.acquire(blocking=False):
            raise RequestError(409, "正在帮你退出并重开微信，请稍等几秒。")
        try:
            with job._lock:
                if job.done.is_set() or job.cancelled.is_set():
                    raise RequestError(409, "这次搜索已结束或已取消，不需要再重开微信。")
                if job.phase != "waiting_wechat":
                    raise RequestError(409, "当前不在等待微信连接阶段，不需要重开微信。")
                if time.monotonic() > job.lease:
                    raise RequestError(409, "搜索等待已超时，请重新点击搜索。")
                dl_pid = job.downloader_pid
                job.lease = max(
                    job.lease,
                    time.monotonic() + LEASE_SECONDS + WECHAT_QUIT_TIMEOUT_SECONDS + WECHAT_RESTART_SETTLE_SECONDS,
                )
            if dl_pid is not None and not service.pid_alive(dl_pid):
                raise RequestError(409, "下载器已退出，请重新开始搜索。")
            outcome = restart_wechat_app(
                cancel=job.cancelled, cache_cleaner=self.wechat_cache_cleaner,
                can_open=job._can_reopen_wechat,
            )
            with job._lock:
                job._wechat_seen_alive = False
                if outcome.get("ok"):
                    job.wechat_restarted_at = time.monotonic()
                if not job.cancelled.is_set():
                    job.wechat_notice = outcome["message"]
            return outcome
        finally:
            job.restart_lock.release()

    def clear_wechat_cache(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        if payload.get("agreed") is not True:
            raise RequestError(403, "请先在网页确认仅挪走视频号网页缓存、不动聊天记录。")
        jid = payload.get("id")
        try:
            job = self.job(owner, jid)
        except RequestError:
            job = self.account_job(owner, jid)
        if not job.restart_lock.acquire(blocking=False):
            raise RequestError(409, "微信正在重开或缓存正在备份，请稍后再试。")
        try:
            with job._lock:
                now = time.monotonic()
                if job.done.is_set() or job.cancelled.is_set() or now > job.lease:
                    raise RequestError(409, "搜索已结束，请重新开始。")
                if job.phase != "waiting_wechat" or job.wechat_wait_started is None:
                    raise RequestError(409, "当前不在等待微信连接阶段，不需要清理缓存。")
                job.lease = max(job.lease, now + LEASE_SECONDS + WECHAT_QUIT_TIMEOUT_SECONDS)
            outcome = self.wechat_cache_cleaner()
            with job._lock:
                if not job.cancelled.is_set():
                    job.wechat_notice = outcome.get("message") or ""
        finally:
            job.restart_lock.release()
        return outcome

    def export(self, owner, body):
        job = self.job(owner, body.get("id"))
        if not job.done.is_set() or job.result is None:
            raise RequestError(409, "请等搜索完成后再导表。")
        visible_result, _ = job.visible_result()
        data = visible_result.copy()
        raw_works = data["作品"] or {}
        works = raw_works if getattr(job, "allow_blocked_works", False) else self._unblocked_works(raw_works)
        ids = body.get("ids")
        sort_by = body.get("sort")
        if not isinstance(sort_by, str) or sort_by not in excel.RADAR_SORTS:
            raise RequestError(400, "请检查导表的排序。")
        if isinstance(ids, list) and any(isinstance(wid, str) and wid in raw_works and wid not in works for wid in ids):
            raise RequestError(400, "已屏蔽账号的作品不能导出，请取消勾选后再试。")
        if (not isinstance(ids, list) or not ids or len(ids) > len(works)
                or any(not isinstance(wid, str) or wid not in works for wid in ids)
                or len(set(ids)) != len(ids)):
            raise RequestError(400, "导出的作品范围无效，请重新勾选。")
        data["作品"] = {wid: radar.sanitize_work_metadata(works[wid]) for wid in ids}
        with tempfile.TemporaryDirectory(prefix="wxc-workbench-") as temp:
            result = excel.build_radar(temp, data, sort_by=sort_by)
            return Path(result["Excel"]).read_bytes()

    def _active_non_batch_network_job_exists(self, allow_job_id=""):
        return (self.setup_running()
                or any(job.id != allow_job_id and (not job.done.is_set() or (
                    job.auto_download_limit > 0 and job.result is not None and not job.session_cleaned
                )) for job in self.jobs.values())
                or any(not job.done.is_set() for job in self.account_jobs.values()))

    def _active_network_job_exists(self, allow_job_id=""):
        if self._active_non_batch_network_job_exists(allow_job_id=allow_job_id):
            return True
        for batch in self.batch_jobs.values():
            if not batch.done.is_set() and any(item["needs_download"] for item in batch.items.values()):
                return True
        return False

    def _parse_task_request(self, body):
        mode = str(body.get("mode") or "script").strip()
        if mode not in ("video", "script"):
            raise RequestError(400, "任务类型只能选下载视频或出稿。")
        quality = str(body.get("quality") or "standard").strip()
        if quality not in radar.feeds.QUALITY_CHOICES:
            raise RequestError(400, "画质只能选省空间、标准或原画。")
        if mode == "video" and quality == "original" and not radar.feeds.ORIGINAL_ENABLED:
            raise RequestError(400, "「高清原画」当前版本暂不可用，请先选择「标准 720p」或「省空间」。")
        if mode == "script":
            quality = "standard"
        draft_lang = str(body.get("draftLang") or ("mandarin" if mode == "script" else "none")).strip()
        if draft_lang not in tasks.DRAFT_LANG_CHOICES:
            raise RequestError(400, "请选择正确的成品稿语言。")
        raw_ids = body.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise RequestError(400, "请先勾选要处理的视频。")
        ids = []
        seen = set()
        for wid in raw_ids:
            if not isinstance(wid, str) or not wid.strip():
                raise RequestError(400, "作品 ID 无效。")
            clean = wid.strip()
            if clean not in seen:
                seen.add(clean)
                ids.append(clean)
        return ids, mode, quality, draft_lang

    def _inspect_works_for_plan(self, current_root, job, rel_folder, ids, mode, quality="standard"):
        works_map = {}
        existing_folder = None
        if job is not None:
            visible_result, _ = job.visible_result()
            works_map = visible_result["作品"]
            cached_path = job.radar_folders.get(str(current_root)) or job.radar_folder
            if cached_path:
                try:
                    cand = storage.ensure_inside_material_root(current_root, cached_path, forbid_symlink=True)
                    if storage.ensure_inside_material_root(current_root, cand / radar.RADAR_RESULT_NAME).is_file():
                        existing_folder = cand
                except UserError:
                    existing_folder = None
        else:
            norm_rel = storage.normalize_radar_rel(current_root, rel_folder)
            if not norm_rel:
                raise RequestError(400, "缺少所属雷达文件夹。")
            existing_folder = storage.ensure_inside_material_root(
                current_root, current_root / norm_rel, forbid_symlink=True,
            )
            radar_file = storage.ensure_inside_material_root(current_root, existing_folder / radar.RADAR_RESULT_NAME)
            if not radar_file.is_file():
                raise RequestError(404, "找不到这批搜索结果的本地记录。")
            works_map = (json.loads(radar_file.read_text(encoding="utf-8")).get("作品") or {})

        plan_items = []
        manifests = tasks.material_manifests(current_root, existing_folder)
        for wid in ids:
            if wid not in works_map:
                raise RequestError(400, f"在搜索结果里找不到作品：{wid}")
            meta = works_map[wid]
            checked = tasks.find_material_video(
                manifests, wid, meta, quality=quality, require_quality=(mode == "video"),
            )
            plan_items.append({
                "workId": wid,
                "title": meta.get("封面标题") or "",
                "blogger": meta.get("博主") or "",
                "needsDownload": not checked["ready"],
                "alreadyReady": checked["ready"],
                "existingMp4": str(checked["mp4"]) if checked["mp4"] else "",
                "widthHeight": checked["width_height"],
                "reason": checked["reason"],
            })
        return plan_items, existing_folder

    def plan_tasks(self, owner, body):
        ids, mode, quality, draft_lang = self._parse_task_request(body)
        job_id = body.get("jobId")
        rel_folder = body.get("radarFolder")
        current_root = self.material_dir()
        job = None
        if isinstance(job_id, str) and job_id.strip():
            job = self.job(owner, job_id.strip())
            if not job.done.is_set() or job.result is None:
                raise RequestError(409, "请等搜索完成后再操作。")
        elif not isinstance(rel_folder, str) or not rel_folder.strip():
            raise RequestError(400, "请先搜索视频后再操作。")

        plan_items, existing_folder = self._inspect_works_for_plan(
            current_root, job, rel_folder, ids, mode, quality=quality,
        )
        needs_network = any(item["needsDownload"] for item in plan_items)
        asr = tasks.asr_tools_status() if mode == "script" else {"ready": True, "missing": []}
        ffmpeg = self.ffmpeg_status()
        ticket = secrets.token_urlsafe(24)
        spec = {
            "job_id": job.id if job else "",
            "radar_folder": storage.to_material_rel(current_root, existing_folder) if existing_folder else str(rel_folder or ""),
            "ids": ids,
            "mode": mode,
            "quality": quality,
            "draft_lang": draft_lang,
            "needs_network": needs_network,
            "retry_mode": bool(body.get("retryMode")),
        }
        with self.lock:
            self.task_offers[owner] = (ticket, spec, time.monotonic() + 300)
            state = self.load_state()
        return {
            "ticket": ticket,
            "needsNetwork": needs_network,
            "needDownloadCount": sum(1 for item in plan_items if item["needsDownload"]),
            "alreadyReadyCount": sum(1 for item in plan_items if item["alreadyReady"]),
            "items": [
                {k: v for k, v in item.items() if k != "existingMp4"}
                for item in plan_items
            ],
            "materialDir": str(current_root),
            "materialDirAnnounced": bool(state.get("material_dir_announced")),
            "asrReady": asr["ready"],
            "asrMissing": asr["missing"],
            "ffmpegReady": ffmpeg["ready"],
            "ffmpegMissing": ffmpeg["missing"],
        }

    def start_asr_repair(self, owner, body=None):
        ffmpeg_only = bool((body or {}).get("ffmpegOnly"))
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            for existing in self.asr_repairs.values():
                if not existing.done.is_set():
                    if existing.owner == owner:
                        return existing.snapshot()
                    raise RequestError(409, "正在补装转文字工具，请稍等完成。")
            job = AsrRepairJob(owner, asset_base_url=self.asset_base_url, ffmpeg_only=ffmpeg_only)
            self.asr_repairs[job.id] = job
        threading.Thread(target=job.run, name="workbench-asr-repair", daemon=True).start()
        return job.snapshot()

    def asr_repair_job(self, owner, repair_id):
        with self.lock:
            job = self.asr_repairs.get(repair_id) if isinstance(repair_id, str) else None
            if not job or job.owner != owner:
                raise RequestError(404, "找不到这次补装任务。")
            return job

    def start_tasks(self, owner, body, *, auto_job=None, auto_candidates=None):
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            offer = self.task_offers.get(owner)
            if not offer or offer[0] != body.get("ticket") or time.monotonic() >= offer[2]:
                raise RequestError(403, "任务确认已失效，请重新提交。")
            spec = dict(offer[1])
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())

        session_job = None
        if spec["job_id"]:
            session_job = self.job(owner, spec["job_id"])
            ctx = self.prepare_job_context(owner, spec["job_id"])
            root = ctx["material_root"]
            radar_folder = ctx["radar_folder"]
            rel_folder = ctx["rel_folder"]
            store = ctx["task_store"]
        else:
            root = self.material_dir()
            rel_folder = storage.normalize_radar_rel(root, spec["radar_folder"])
            radar_folder = storage.ensure_inside_material_root(root, root / rel_folder, forbid_symlink=True)
            store = self.task_store(material_root=root)

        radar_file = storage.ensure_inside_material_root(root, radar_folder / radar.RADAR_RESULT_NAME)
        radar_data = json.loads(radar_file.read_text(encoding="utf-8"))
        works_map = radar_data.get("作品") or {}
        manifests = tasks.material_manifests(root, radar_folder)

        def build_work_items(target_ids):
            if session_job is not None:
                for wid in target_ids:
                    cover = (session_job.result["作品"].get(wid) or {}).get("_coverUrl")
                    if cover and wid in works_map:
                        works_map[wid]["_coverUrl"] = cover
            items = []
            for wid in target_ids:
                if wid not in works_map:
                    raise RequestError(400, f"在雷达目录中找不到作品：{wid}")
                meta = works_map[wid]
                checked = tasks.find_material_video(
                    manifests, wid, meta,
                    quality=spec["quality"], require_quality=(spec["mode"] == "video"),
                )
                items.append({
                    "work_id": wid,
                    "work_meta": meta,
                    "needs_download": not checked["ready"],
                    "retry_mode": spec["retry_mode"],
                    "existing_mp4": checked["mp4"],
                })
            return items

        work_items = build_work_items(spec["ids"])

        actual_needs_network = any(item["needs_download"] for item in work_items)
        if not self.ffmpeg_status()["ready"]:
            return {
                "needsFfmpegRepair": True,
                "asrReady": False,
                "asrMissing": ["视频检查工具（FFmpeg）"],
                "radarFolder": rel_folder,
            }
        agreed = body.get("agreed") is True
        if actual_needs_network and not agreed:
            if spec["needs_network"]:
                raise RequestError(403, "请先在网页弹窗同意本次下载临时调整上网设置。")
            new_ticket = secrets.token_urlsafe(24)
            updated_spec = {
                **spec,
                "job_id": "",
                "radar_folder": rel_folder,
                "needs_network": True,
            }
            with self.lock:
                self.task_offers[owner] = (new_ticket, updated_spec, time.monotonic() + 300)
            return {
                "needsNetwork": True,
                "reconfirm": True,
                "ticket": new_ticket,
                "radarFolder": rel_folder,
                "needDownloadCount": sum(1 for item in work_items if item["needs_download"]),
                "reason": "检测到部分视频需要下载，请先同意临时调整上网设置。",
            }

        # 顺便下载任务在最终入队前持名单锁复核，防止确认之后、入队之前完成屏蔽导致屏蔽账号入队。
        list_guard = self._account_lists_lock() if auto_job is not None else contextlib.nullcontext()
        with list_guard:
            if auto_job is not None:
                current_blocked = self._blocked_usernames_unlocked()
                if auto_candidates is not None:
                    candidate_ids, desired_count = auto_candidates
                    eligible_ids = [
                        wid for wid in candidate_ids
                        if wid in works_map and str((works_map[wid] or {}).get("博主username") or "").strip() not in current_blocked
                    ]
                    final_ids = eligible_ids[:desired_count]
                else:
                    final_ids = [
                        wid for wid in spec["ids"]
                        if wid in works_map and str((works_map[wid] or {}).get("博主username") or "").strip() not in current_blocked
                    ]
                if not final_ids:
                    with self.lock:
                        current_offer = self.task_offers.get(owner)
                        if current_offer and current_offer[0] == body.get("ticket"):
                            self.task_offers.pop(owner, None)
                    raise RequestError(409, "已屏蔽账号的作品不会顺便下载。")
                if final_ids != spec["ids"]:
                    if len(final_ids) > len(spec["ids"]):
                        try:
                            self._check_auto_download_space({
                                "count": len(final_ids),
                                "estimatedBytes": len(final_ids) * AUTO_DOWNLOAD_ESTIMATE_BYTES,
                            }, material_root=root)
                        except RequestError:
                            with self.lock:
                                current_offer = self.task_offers.get(owner)
                                if current_offer and current_offer[0] == body.get("ticket"):
                                    self.task_offers.pop(owner, None)
                            raise
                    work_items = build_work_items(final_ids)
                    actual_needs_network = any(item["needs_download"] for item in work_items)

            with self.lock:
                if self.closing:
                    raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
                current_offer = self.task_offers.get(owner)
                if not current_offer or current_offer[0] != body.get("ticket"):
                    raise RequestError(403, "任务确认已失效，请重新提交。")
                if auto_job and (auto_job.cancelled.is_set() or auto_job.resumed_from_sleep()
                                 or time.monotonic() > auto_job.lease):
                    raise RequestError(409, "这次下载选择已结束，请重新搜索。")
                if actual_needs_network and self._active_non_batch_network_job_exists(allow_job_id=auto_job.id if auto_job else ""):
                    raise RequestError(409, "本机正在执行搜索、安装或下载任务，请等当前操作结束。")
                prior_network_batches = [
                    existing for existing in self.batch_jobs.values()
                    if not existing.done.is_set() and any(item["needs_download"] for item in existing.items.values())
                ] if (actual_needs_network and not auto_job) else []
                self.task_offers.pop(owner, None)
                if not self.load_state().get("material_dir_announced"):
                    self.save_state({"material_dir_announced": True})

                raw_mem = ((session_job.result or {}).get("_memory_entries") or {}) if session_job is not None else {}
                final_id_set = {str(item["work_id"]) for item in work_items if not item.get("retry_mode")}
                task_memory_entries = {wid: entry for wid, entry in raw_mem.items() if str(wid) in final_id_set}
                batch = tasks.BatchTaskJob(
                    owner,
                    material_root=root,
                    radar_folder=radar_folder,
                    rel_folder=rel_folder,
                    task_store=store,
                    work_items=work_items,
                    mode=spec["mode"],
                    quality=spec["quality"],
                    draft_lang=spec["draft_lang"],
                    needs_wechat_restart=needs_restart,
                    pause_seconds=self.download_pause_seconds,
                    download_concurrency=self.download_concurrency,
                    on_connected=self.mark_wechat_connected,
                    on_recovery_status=self.record_recovery_status,
                    api_factory=self.api_factory,
                    asset_base_url=self.asset_base_url,
                    deepseek_model=self.deepseek_model,
                    deepseek_base_url=self.deepseek_base_url,
                    deepseek_key_fetcher=self.resolve_deepseek_key,
                    deepseek_requester=self.deepseek_requester,
                    on_download_complete=self.record_download_duration,
                    session_pid=auto_job.downloader_pid if auto_job else None,
                    cancel_to_paused=bool(auto_job),
                    page_lease_seconds=DOWNLOAD_LEASE_SECONDS if actual_needs_network and not auto_job else None,
                    memory_entries=task_memory_entries,
                )
                while len(self.batch_jobs) >= 24:
                    self.batch_jobs.pop(next(iter(self.batch_jobs)))
                self.batch_jobs[batch.id] = batch
        threading.Thread(target=self._run_batch_job, args=(batch, prior_network_batches), name="workbench-tasks", daemon=True).start()
        return {"batchId": batch.id, "radarFolder": rel_folder, "tasks": batch.snapshot()["items"]}

    def _run_batch_job(self, batch, prior_network_batches):
        for prev in prior_network_batches:
            while not prev.done.wait(0.2):
                batch.renew_page_lease()
                if batch.cancelled.is_set() or self.closing:
                    break
            if batch.cancelled.is_set() or self.closing:
                break
        if batch.cancelled.is_set() or self.closing:
            if batch.cancel_to_paused:
                batch._pause_remaining(batch.ordered_ids, "已暂停，点「全部开始」继续。")
            else:
                batch._mark_remaining_interrupted("已取消，点「继续」接着下")
            with batch._lock:
                batch.phase = "done"
                batch.stage = "处理结束"
            batch.done.set()
            return
        if prior_network_batches:
            with self.lock:
                pending_warning = str(self.load_state().get("pending_recovery_warning") or "").strip()
            if pending_warning:
                msg = "上网设置尚未核对恢复，请先按提示恢复上网设置并重新检查环境后再继续。"
                batch.error = msg
                batch._mark_remaining_interrupted(msg, error_code="recovery_failed")
                with batch._lock:
                    batch.phase = "done"
                    batch.stage = "处理结束"
                batch.done.set()
                return
            batch.renew_page_lease()
        batch.run()

    def retry_task(self, owner, body):
        with self.lock:
            pending_warning = str(self.load_state().get("pending_recovery_warning") or "").strip()
        if pending_warning:
            raise RequestError(409, "上网设置尚未核对恢复，请先按提示恢复上网设置并重新检查环境后再继续。")
        wid = str(body.get("workId") or "").strip()
        if not wid:
            raise RequestError(400, "缺少要重试的作品 ID。")
        rel_folder = str(body.get("radarFolder") or "").strip()
        job_id = str(body.get("jobId") or "").strip()
        current_root = self.material_dir()
        if not rel_folder and job_id:
            ctx = self.prepare_job_context(owner, job_id)
            rel_folder = ctx["rel_folder"]
            current_root = ctx["material_root"]
        if not rel_folder:
            existing_list = self.task_store(material_root=current_root).find_by_work_id(wid)
            if len(existing_list) == 1 and existing_list[0].get("所属雷达文件夹"):
                rel_folder = existing_list[0]["所属雷达文件夹"]
            else:
                raise RequestError(400, "缺少所属雷达文件夹，请重新发起。")

        norm_rel = storage.normalize_radar_rel(current_root, rel_folder)
        radar_folder = storage.ensure_inside_material_root(
            current_root, current_root / norm_rel, forbid_symlink=True,
        )
        radar_file = storage.ensure_inside_material_root(current_root, radar_folder / radar.RADAR_RESULT_NAME)
        if not radar_file.is_file():
            raise RequestError(404, "找不到这批作品的本地目录。")
        works_map = (json.loads(radar_file.read_text(encoding="utf-8")).get("作品") or {})
        if wid not in works_map:
            raise RequestError(404, "在这批目录里找不到该作品。")
        meta = works_map[wid]

        store = self.task_store(material_root=current_root)
        prev = store.get(wid, radar_folder=norm_rel) or {}
        mode = str(body.get("mode") or prev.get("模式") or "script").strip()
        if mode not in ("video", "script"):
            mode = "script"
        quality = str(body.get("quality") or "standard").strip()
        if mode == "script" or quality not in radar.feeds.QUALITY_CHOICES:
            quality = "standard"
        draft_lang = str(body.get("draftLang") or prev.get("成品稿语言") or ("mandarin" if mode == "script" else "none")).strip()
        if draft_lang not in tasks.DRAFT_LANG_CHOICES:
            draft_lang = "mandarin" if mode == "script" else "none"
        checked = tasks.find_material_video(
            tasks.material_manifests(current_root, radar_folder), wid, meta,
            quality=quality, require_quality=(mode == "video"),
        )
        has_raw_transcript = bool(
            mode == "script"
            and checked["ready"]
            and checked["mp4"] is not None
            and tasks.inspect_existing_transcript(checked["mp4"]) is not None
        )
        if mode == "script" and not has_raw_transcript:
            asr = tasks.asr_tools_status()
            if not asr.get("ready"):
                return {
                    "needsAsrRepair": True,
                    "asrReady": False,
                    "asrMissing": [str(x) for x in (asr.get("missing") or [])],
                    "radarFolder": norm_rel,
                }
        ffmpeg = self.ffmpeg_status()
        if not ffmpeg["ready"]:
            return {
                "needsFfmpegRepair": True,
                "asrReady": False,
                "asrMissing": ffmpeg["missing"],
                "radarFolder": norm_rel,
            }
        needs_network = not checked["ready"]

        if needs_network and (not body.get("ticket") or body.get("agreed") is not True):
            ticket = secrets.token_urlsafe(24)
            spec = {
                "job_id": "",
                "radar_folder": norm_rel,
                "ids": [wid],
                "mode": mode,
                "quality": quality,
                "draft_lang": draft_lang,
                "needs_network": True,
                "retry_mode": True,
            }
            with self.lock:
                self.task_offers[owner] = (ticket, spec, time.monotonic() + 300)
            return {
                "needsNetwork": True,
                "ticket": ticket,
                "workId": wid,
                "radarFolder": norm_rel,
            }

        if needs_network:
            return self.start_tasks(owner, {"ticket": body.get("ticket"), "agreed": True})

        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())

        batch = tasks.BatchTaskJob(
            owner,
            material_root=current_root,
            radar_folder=radar_folder,
            rel_folder=norm_rel,
            task_store=store,
            work_items=[{
                "work_id": wid,
                "work_meta": meta,
                "needs_download": False,
                "retry_mode": True,
                "existing_mp4": checked["mp4"],
            }],
            mode=mode,
            quality=quality,
            draft_lang=draft_lang,
            needs_wechat_restart=needs_restart,
            pause_seconds=self.download_pause_seconds,
            download_concurrency=self.download_concurrency,
            on_connected=self.mark_wechat_connected,
            on_recovery_status=self.record_recovery_status,
            api_factory=self.api_factory,
            page_lease_seconds=DOWNLOAD_LEASE_SECONDS,
            asset_base_url=self.asset_base_url,
            deepseek_model=self.deepseek_model,
            deepseek_base_url=self.deepseek_base_url,
            deepseek_key_fetcher=self.resolve_deepseek_key,
            deepseek_requester=self.deepseek_requester,
            on_download_complete=self.record_download_duration,
        )
        with self.lock:
            while len(self.batch_jobs) >= 24:
                self.batch_jobs.pop(next(iter(self.batch_jobs)))
            self.batch_jobs[batch.id] = batch
        threading.Thread(target=batch.run, name="workbench-task-retry", daemon=True).start()
        return {
            "needsNetwork": False,
            "batchId": batch.id,
            "radarFolder": norm_rel,
            "tasks": batch.snapshot()["items"],
        }

    def _checked_media_path(self, root, rel_path, kind):
        storage.ensure_not_private_path(root, forbidden_dirs=(self.state_dir,))
        resolved = storage.resolve_material_path(root, rel_path, forbid_symlink=True)
        storage.ensure_not_private_path(resolved, forbidden_dirs=(self.state_dir,))
        if not resolved.is_file():
            raise RequestError(404, "找不到要打开的文件。")
        allowed = {"frame": {".jpg", ".jpeg"}, "video": {".mp4", ".mov", ".m4v", ".webm"}}
        if kind not in allowed or resolved.suffix.lower() not in allowed[kind]:
            raise RequestError(403, "只允许打开素材里的视频和画面。")
        return resolved

    def _issue_media_url(self, owner, root, rel_path, kind):
        now_mono = time.monotonic()
        for key, value in list(self.media_tickets.items()):
            if value["expires"] <= now_mono:
                self.media_tickets.pop(key, None)
        while len(self.media_tickets) >= 4096:
            self.media_tickets.pop(next(iter(self.media_tickets)))
        resolved = storage.resolve_material_path(root, rel_path) if isinstance(rel_path, str) else rel_path
        rel = storage.to_material_rel(root, resolved)
        # 同一个文件在口令还剩两分钟以上时沿用旧网址：网页每秒刷新进度时图片地址不变，就不会重新加载、不闪。
        for ticket, value in self.media_tickets.items():
            if (value["owner"] == owner and value["root"] == Path(root) and value["path"] == rel
                    and value["kind"] == kind and value["expires"] - now_mono > 120):
                return "/api/media/stream?ticket=" + ticket
        ticket = secrets.token_urlsafe(32)
        self.media_tickets[ticket] = {
            "owner": owner, "root": Path(root), "path": rel,
            "kind": kind, "expires": now_mono + MEDIA_TICKET_SECONDS,
        }
        return "/api/media/stream?ticket=" + ticket

    def create_media_ticket(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        kind = str(payload.get("kind") or "")
        root = self.material_dir()
        try:
            resolved = self._checked_media_path(root, payload.get("path"), kind)
        except UserError as error:
            raise RequestError(403, scrub(error)) from error
        with self.lock:
            url = self._issue_media_url(owner, root, resolved, kind)
        return {"url": url, "expiresIn": MEDIA_TICKET_SECONDS}

    def resolve_media_ticket(self, ticket):
        with self.lock:
            item = self.media_tickets.get(str(ticket or ""))
            if not item or item["expires"] <= time.monotonic():
                raise RequestError(401, "播放口令已失效，请刷新")
            item = dict(item)
        try:
            resolved = self._checked_media_path(item["root"], item["path"], item["kind"])
        except UserError as error:
            raise RequestError(403, scrub(error)) from error
        return resolved, item["kind"]

    def _task_with_media(self, owner, root, item, radar_cache):
        result = dict(item)
        result["id"] = str(result.get("workId") or "")
        wid = result["id"]
        rel_folder = str(result.get("radarFolder") or "")
        meta = None
        for job in self.jobs.copy().values():
            if job.owner != owner or not job.result or wid not in (job.result.get("作品") or {}):
                continue
            cached = job.radar_folders.get(str(root)) or job.radar_folder
            if not cached:
                continue
            try:
                if storage.to_material_rel(root, cached) == rel_folder:
                    meta = job.result["作品"][wid]
                    break
            except UserError:
                continue
        if meta is None and rel_folder:
            if rel_folder not in radar_cache:
                try:
                    folder = storage.resolve_material_path(root, rel_folder, forbid_symlink=True)
                    radar_file = storage.ensure_inside_material_root(root, folder / radar.RADAR_RESULT_NAME)
                    data = json.loads(radar_file.read_text(encoding="utf-8")) if radar_file.is_file() else {}
                    radar_cache[rel_folder] = data.get("作品") or {}
                except (UserError, OSError, ValueError):
                    radar_cache[rel_folder] = {}
            meta = radar_cache[rel_folder].get(wid)
        if meta:
            result["title"] = tasks.work_title({**meta, "封面标题": result.get("title") or meta.get("封面标题")}, wid)
            public = public_work(meta)
        else:
            manifests = radar_cache.setdefault(None, {})
            if rel_folder not in manifests:
                try:
                    folder = storage.resolve_material_path(root, rel_folder)
                    manifests[rel_folder] = manifest.Manifest.load(folder).works if manifest.Manifest.exists(folder) else {}
                except (UserError, OSError, ValueError):
                    manifests[rel_folder] = {}
            local_meta = manifests[rel_folder].get(wid, {})
            result["title"] = tasks.work_title({**local_meta, "封面标题": result.get("title") or local_meta.get("封面标题")}, wid)
            public = {}
        if public:
            for key, value in public.items():
                if key != "id":
                    result.setdefault(key, value)
        files = result.get("files") or {}
        with self.lock:
            for file_key, url_key, kind in (
                ("封面", "coverUrl", "frame"), ("视频画面", "frameUrl", "frame"), ("视频", "videoUrl", "video"),
            ):
                if files.get(file_key):
                    try:
                        checked = self._checked_media_path(root, files[file_key], kind)
                        result[url_key] = self._issue_media_url(owner, root, checked, kind)
                    except (UserError, RequestError, OSError):
                        continue
        return result

    @staticmethod
    def _drop_missing_files(root, item):
        """同事在电脑里删了视频或文稿：已完成的记录去掉不存在的文件；视频和稿都没了就不再列出。
        只改返回给网页的内容，不动任务记录文件。"""
        if item.get("step") not in ("done", "skipped"):
            return item
        files = item.get("files") or {}
        kept = {}
        for key, rel in files.items():
            try:
                if rel and storage.resolve_material_path(root, rel).is_file():
                    kept[key] = rel
            except (UserError, OSError, ValueError, TypeError):
                continue
        if not any(kept.get(key) for key in ("视频", "普通话稿", "粤语逐字稿", "原始识别稿")):
            return None
        return item if kept == files else {**item, "files": kept}

    def list_tasks(self, owner):
        current_root = Path(self.material_dir()).resolve()
        self.sync_team_uploads()
        live_by_key = {}
        active_batches = []
        active_keys = set()
        with self.lock:
            batches = [b for b in self.batch_jobs.values() if b.material_root == current_root]
            state = self.load_state()
        recovery_alert = str(state.get("pending_recovery_warning") or "")
        for batch in batches:
            snap = batch.snapshot()
            if snap["done"]:
                continue
            active_keys.update(item["taskKey"] for item in snap["items"])
            if batch.owner == owner:
                batch.renew_page_lease()
                active_batches.append({
                    "id": snap["id"],
                    "phase": snap["phase"],
                    "stage": snap["stage"],
                    "radarFolder": snap["radarFolder"],
                    "networkChanged": snap["networkChanged"],
                    "recovery": snap["recovery"],
                })
            for item in snap["items"]:
                live_by_key[item["taskKey"]] = item

        items = []
        seen_keys = set()
        for row in self.task_store(material_root=current_root).list_tasks():
            key = str(row.get("任务键") or "")
            if key in live_by_key:
                items.append(live_by_key[key])
                seen_keys.add(key)
                continue
            step = row.get("步骤") or "queued"
            if not isinstance(step, str):
                continue
            orphan = step in storage.ACTIVE_TASK_STATES and key not in active_keys
            items.append({
                "taskKey": key,
                "workId": str(row.get("作品ID") or ""),
                "radarFolder": str(row.get("所属雷达文件夹") or ""),
                "title": str(row.get("封面标题") or ""),
                "blogger": str(row.get("博主") or ""),
                "date": str(row.get("发布日期") or ""),
                "mode": str(row.get("模式") or "script"),
                "quality": str(row.get("画质") or "standard"),
                "draftLang": str(row.get("成品稿语言") or "mandarin"),
                "step": "interrupted" if orphan else step,
                "progress": 100 if step in ("done", "skipped") else 0,
                "failedStep": str(row.get("失败步骤") or row.get("中断前步骤") or (step if orphan else "")),
                "errorCode": "interrupted" if orphan else str(row.get("错误码") or ""),
                "error": "已中断，点「继续」接着处理" if orphan else str(row.get("失败原因") or ""),
                "note": str(row.get("说明") or ""),
                "lang": str(row.get("识别语种") or ""),
                "files": dict(row.get("结果文件") or {}),
                "updatedAt": str(row.get("更新时间") or ""),
            })
        for key, item in live_by_key.items():
            if key not in seen_keys:
                items.append(item)

        items = [item for item in (self._drop_missing_files(current_root, item) for item in items) if item]
        radar_cache = {}
        items = [self._task_with_media(owner, current_root, item, radar_cache) for item in items]
        return {
            "materialDir": str(current_root),
            "tasks": items,
            "activeBatches": active_batches,
            "running": bool(active_batches),
            "recoveryAlert": recovery_alert,
        }

    def dismiss_tasks(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        keys = payload.get("taskKeys")
        if not isinstance(keys, list) or not keys or len(keys) > 2000 or not all(isinstance(k, str) for k in keys):
            raise RequestError(400, "请选择要清掉的记录。")
        with self.lock:
            batches = list(self.batch_jobs.values())
        running = {
            item["taskKey"]
            for batch in batches
            for item in (lambda snap: [] if snap["done"] else snap["items"])(batch.snapshot())
        }
        removed = self.task_store(material_root=self.material_dir()).dismiss(
            [k for k in keys if k not in running],
            allowed_steps=storage.ACTIVE_TASK_STATES | {"failed", "interrupted", "paused"},
        )
        return {"removed": removed}
    def cancel_tasks(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        batch_id = payload.get("batchId")
        task_key = payload.get("taskKey")
        if task_key is not None:
            if not isinstance(task_key, str) or not task_key:
                raise RequestError(400, "请选择要取消的排队任务。")
            with self.lock:
                batches = [batch for batch in self.batch_jobs.values()
                           if batch.owner == owner and not batch.done.is_set()]
            for batch in batches:
                if batch.cancel_queued(task_key):
                    return {"cancelled": 1}
            raise RequestError(409, "这条已开始处理，请看当前状态。")
        cancelled = 0
        with self.lock:
            for bid, batch in self.batch_jobs.items():
                if batch.owner != owner:
                    continue
                if batch_id and bid != batch_id:
                    continue
                if not batch.done.is_set():
                    batch.cancelled.set()
                    cancelled += 1
        return {"cancelled": cancelled}

    def pause_all_tasks(self, owner):
        paused = 0
        with self.lock:
            batches = [batch for batch in self.batch_jobs.values() if batch.owner == owner and not batch.done.is_set()]
        for batch in batches:
            if any(item["step"] in ("queued", "downloading") for item in batch.items.values()):
                batch.pause_requested.set()
                paused += 1
        return {"paused": paused}

    def _resume_work_items(self, root, selected_keys=None):
        store = self.task_store(material_root=root)
        manifests = tasks.material_manifests(root)
        rows = [
            row for row in store.list_tasks()
            if str(row.get("步骤") or "queued") in storage.ACTIVE_TASK_STATES | {"paused", "interrupted", "failed"}
            and (selected_keys is None or row.get("任务键") in selected_keys)
        ]
        with self.lock:
            active_keys = {
                item["taskKey"]
                for batch in self.batch_jobs.values() if not batch.done.is_set()
                for item in batch.snapshot()["items"]
            }
        work_items = []
        for row in rows:
            key = str(row.get("任务键") or "")
            if key in active_keys:
                continue
            rel_folder = storage.normalize_radar_rel(root, row.get("所属雷达文件夹"))
            folder = storage.ensure_inside_material_root(root, root / rel_folder, forbid_symlink=True)
            radar_file = storage.ensure_inside_material_root(root, folder / radar.RADAR_RESULT_NAME)
            if not radar_file.is_file():
                raise RequestError(404, "找不到部分任务的本地记录，请单独点「重试」。")
            works = json.loads(radar_file.read_text(encoding="utf-8")).get("作品") or {}
            wid = str(row.get("作品ID") or "")
            if wid not in works:
                raise RequestError(404, "部分作品记录已变化，请单独点「重试」。")
            meta = works[wid]
            mode = str(row.get("模式") or "script")
            if mode not in ("video", "script"):
                mode = "script"
            quality = str(row.get("画质") or "standard")
            if mode == "script" or quality not in radar.feeds.QUALITY_CHOICES:
                quality = "standard"
            draft_lang = str(row.get("成品稿语言") or ("mandarin" if mode == "script" else "none"))
            if draft_lang not in tasks.DRAFT_LANG_CHOICES:
                draft_lang = "mandarin" if mode == "script" else "none"
            checked = tasks.find_material_video(
                manifests, wid, meta, quality=quality, require_quality=(mode == "video"),
            )
            work_items.append({
                "work_id": wid,
                "work_meta": meta,
                "radar_folder": folder,
                "rel_folder": rel_folder,
                "mode": mode,
                "quality": quality,
                "draft_lang": draft_lang,
                "needs_download": not checked["ready"],
                "retry_mode": True,
                "existing_mp4": checked["mp4"],
            })
        return work_items

    def resume_all_tasks(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        if str(self.load_state().get("pending_recovery_warning") or "").strip():
            raise RequestError(409, "上网设置尚未核对恢复，请先按提示恢复并重新检查环境。")
        root = Path(self.material_dir()).expanduser().resolve()
        ticket = str(payload.get("ticket") or "")
        selected_keys = None
        if ticket:
            with self.lock:
                offer = self.resume_offers.get(owner)
            if (not offer or offer[0] != ticket or time.monotonic() >= offer[2]
                    or payload.get("agreed") is not True):
                raise RequestError(403, "请先同意本次继续下载临时调整上网设置。")
            selected_keys = offer[1]
        elif "taskKeys" in payload:
            keys = payload["taskKeys"]
            if (not isinstance(keys, list) or not keys or len(keys) > 2000
                    or not all(isinstance(key, str) and key for key in keys)):
                raise RequestError(400, "请选择要继续的任务。")
            selected_keys = set(keys)
        work_items = self._resume_work_items(root, selected_keys)
        if not work_items:
            raise RequestError(409, "没有可开始的条目。")
        needs_network = any(item["needs_download"] for item in work_items)
        if not ticket:
            ticket = secrets.token_urlsafe(24)
            with self.lock:
                self.resume_offers[owner] = (
                    ticket,
                    tuple(storage.make_task_key(item["rel_folder"], item["work_id"]) for item in work_items),
                    time.monotonic() + 300,
                )
            return {"ticket": ticket, "needsNetwork": needs_network, "count": len(work_items), "scoped": selected_keys is not None}
        if not self.ffmpeg_status()["ready"]:
            return {"needsFfmpegRepair": True, "asrMissing": ["视频检查工具（FFmpeg）"]}
        if needs_network:
            self._check_auto_download_space({
                "count": sum(1 for item in work_items if item["needs_download"]),
                "estimatedBytes": sum(1 for item in work_items if item["needs_download"]) * AUTO_DOWNLOAD_ESTIMATE_BYTES,
            })
        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")
            if any(not batch.done.is_set() for batch in self.batch_jobs.values()):
                raise RequestError(409, "本机还有任务在处理，请等它结束后再开始。")
            state = self.load_state()
            needs_restart = (not state.get("wechat_connected_ever")
                             or state.get("last_script_version") != service.bundled_script_version())
            self.resume_offers.pop(owner, None)
        first = work_items[0]
        batch = tasks.BatchTaskJob(
            owner,
            material_root=root,
            radar_folder=first["radar_folder"],
            rel_folder=first["rel_folder"],
            task_store=self.task_store(material_root=root),
            work_items=work_items,
            mode=first["mode"],
            quality=first["quality"],
            draft_lang=first["draft_lang"],
            needs_wechat_restart=needs_restart,
            pause_seconds=self.download_pause_seconds,
            download_concurrency=self.download_concurrency,
            on_connected=self.mark_wechat_connected,
            on_recovery_status=self.record_recovery_status,
            on_download_complete=self.record_download_duration,
            api_factory=self.api_factory,
            page_lease_seconds=DOWNLOAD_LEASE_SECONDS,
            asset_base_url=self.asset_base_url,
            deepseek_model=self.deepseek_model,
            deepseek_base_url=self.deepseek_base_url,
            deepseek_key_fetcher=self.resolve_deepseek_key,
            deepseek_requester=self.deepseek_requester,
        )
        with self.lock:
            while len(self.batch_jobs) >= 24:
                self.batch_jobs.pop(next(iter(self.batch_jobs)))
            self.batch_jobs[batch.id] = batch
        threading.Thread(target=batch.run, name="workbench-tasks-resume", daemon=True).start()
        return {"batchId": batch.id, "tasks": batch.snapshot()["items"]}

    def open_file(self, owner, body):
        rel_path = body.get("path") if isinstance(body, dict) else None
        reveal = bool(body.get("reveal")) if isinstance(body, dict) else False
        current_root = self.material_dir()
        try:
            storage.ensure_not_private_path(current_root, forbidden_dirs=(self.state_dir,))
            resolved = storage.resolve_material_path(current_root, rel_path, forbid_symlink=True)
            storage.ensure_not_private_path(resolved, forbidden_dirs=(self.state_dir,))
            return tasks.open_material_file(
                current_root, rel_path, reveal=reveal, opener=self.file_opener,
            )
        except FileNotFoundError as err:
            raise RequestError(404, str(err)) from err
        except UserError as err:
            raise RequestError(403, scrub(err)) from err

    def read_file(self, owner, body):
        rel_path = body.get("path") if isinstance(body, dict) else None
        current_root = self.material_dir()
        try:
            storage.ensure_not_private_path(current_root, forbidden_dirs=(self.state_dir,))
            resolved = storage.resolve_material_path(current_root, rel_path, forbid_symlink=True)
            storage.ensure_not_private_path(resolved, forbidden_dirs=(self.state_dir,))
            return tasks.read_material_file(current_root, rel_path)
        except FileNotFoundError as err:
            raise RequestError(404, str(err)) from err
        except UserError as err:
            raise RequestError(403, scrub(err)) from err

    def repolish_task(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        if payload.get("confirmed") is not True:
            raise RequestError(400, "重新整理会覆盖已有成品稿，请先确认后再操作。")
        wid = str(payload.get("workId") or "").strip()
        if not wid:
            raise RequestError(400, "缺少要重新整理的作品 ID。")
        rel_folder = str(payload.get("radarFolder") or "").strip()
        current_root = self.material_dir()
        if not rel_folder:
            existing_list = self.task_store(material_root=current_root).find_by_work_id(wid)
            if len(existing_list) == 1 and existing_list[0].get("所属雷达文件夹"):
                rel_folder = existing_list[0]["所属雷达文件夹"]
            else:
                raise RequestError(400, "缺少所属雷达文件夹。")
        norm_rel = storage.normalize_radar_rel(current_root, rel_folder)
        radar_folder = storage.ensure_inside_material_root(
            current_root, current_root / norm_rel, forbid_symlink=True,
        )
        radar_file = storage.ensure_inside_material_root(current_root, radar_folder / radar.RADAR_RESULT_NAME)
        if not radar_file.is_file():
            raise RequestError(404, "找不到这批作品的本地目录。")
        works_map = (json.loads(radar_file.read_text(encoding="utf-8")).get("作品") or {})
        if wid not in works_map:
            raise RequestError(404, "在这批目录里找不到该作品。")
        meta = works_map[wid]

        store = self.task_store(material_root=current_root)
        prev = store.get(wid, radar_folder=norm_rel) or {}
        draft_lang = str(payload.get("draftLang") or prev.get("成品稿语言") or "mandarin").strip()
        if draft_lang not in ("mandarin", "cantonese", "both"):
            draft_lang = "mandarin"

        checked = tasks.find_material_video(tasks.material_manifests(current_root, radar_folder), wid, meta)
        if not checked["ready"] or not checked["mp4"]:
            raise RequestError(400, "本地找不到已验收的视频文件，请先重新出稿下载视频。")

        with self.lock:
            if self.closing:
                raise RequestError(503, "本机助手正在退出，请重新启动后再试。")

        batch = tasks.BatchTaskJob(
            owner,
            material_root=current_root,
            radar_folder=radar_folder,
            rel_folder=norm_rel,
            task_store=store,
            work_items=[{
                "work_id": wid,
                "work_meta": meta,
                "needs_download": False,
                "retry_mode": True,
                "existing_mp4": checked["mp4"],
            }],
            mode="script",
            quality="standard",
            draft_lang=draft_lang,
            force_repolish=True,
            pause_seconds=self.download_pause_seconds,
            download_concurrency=self.download_concurrency,
            on_connected=self.mark_wechat_connected,
            on_recovery_status=self.record_recovery_status,
            api_factory=self.api_factory,
            asset_base_url=self.asset_base_url,
            deepseek_model=self.deepseek_model,
            deepseek_base_url=self.deepseek_base_url,
            deepseek_key_fetcher=self.resolve_deepseek_key,
            deepseek_requester=self.deepseek_requester,
            on_download_complete=self.record_download_duration,
        )
        with self.lock:
            while len(self.batch_jobs) >= 24:
                self.batch_jobs.pop(next(iter(self.batch_jobs)))
            self.batch_jobs[batch.id] = batch
        threading.Thread(target=batch.run, name="workbench-task-repolish", daemon=True).start()
        return {
            "batchId": batch.id,
            "radarFolder": norm_rel,
            "tasks": batch.snapshot()["items"],
        }

    def export_scripts(self, owner, body):
        payload = body if isinstance(body, dict) else {}
        fmt = str(payload.get("format") or "docx").strip().lower()
        content = str(payload.get("content") or "mandarin").strip().lower()
        multi_mode = str(payload.get("multiMode") or "zip").strip().lower()
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise RequestError(400, "请先选择要导出的文稿。")
        if content not in doc_export.CONTENT_LABELS:
            raise RequestError(400, "导出内容只能选普通话稿、粤语逐字稿或原始识别稿。")

        file_key = doc_export.CONTENT_LABELS[content][0]
        current_root = self.material_dir()
        try:
            storage.ensure_not_private_path(current_root, forbidden_dirs=(self.state_dir,))
        except UserError as err:
            raise RequestError(403, scrub(err)) from err
        store = self.task_store(material_root=current_root)
        resolved_items = []
        radar_cache = {}

        for entry in raw_items:
            if not isinstance(entry, dict):
                raise RequestError(400, "导出条目格式无效。")
            if "path" in entry:
                raise RequestError(403, "导出接口只允许导出任务已登记的文稿，不支持按文件路径直接读取。")

            wid = str(entry.get("workId") or "").strip()
            rel_folder = str(entry.get("radarFolder") or "").strip()
            if not wid:
                raise RequestError(400, "缺少作品 ID。")
            task_row = store.get(wid, radar_folder=rel_folder) if rel_folder else store.get(wid)
            if not task_row:
                raise RequestError(404, f"找不到作品 {wid} 的文稿记录。")
            files = task_row.get("结果文件") or {}
            rel_path = files.get(file_key)
            if not rel_path:
                raise RequestError(400, f"作品「{task_row.get('封面标题') or wid}」还没有「{file_key}」。")
            try:
                resolved_script = storage.resolve_material_path(current_root, rel_path, forbid_symlink=True)
                storage.ensure_not_private_path(resolved_script, forbidden_dirs=(self.state_dir,))
            except UserError as err:
                raise RequestError(403, scrub(err)) from err
            forward = entry.get("forward")
            rf = task_row.get("所属雷达文件夹") or rel_folder
            if forward is None and rf:
                if rf not in radar_cache:
                    try:
                        r_abs = storage.ensure_inside_material_root(current_root, current_root / rf, forbid_symlink=True)
                        r_file = storage.ensure_inside_material_root(current_root, r_abs / radar.RADAR_RESULT_NAME)
                        radar_cache[rf] = json.loads(r_file.read_text(encoding="utf-8")).get("作品") or {} if r_file.is_file() else {}
                    except (UserError, OSError, ValueError):
                        radar_cache[rf] = {}
                w_meta = radar_cache[rf].get(wid) or {}
                forward = (w_meta.get("数据") or {}).get("转发")
            resolved_items.append({
                "rel_path": rel_path,
                "title": str(task_row.get("封面标题") or wid),
                "blogger": str(task_row.get("博主") or ""),
                "date": str(task_row.get("发布日期") or ""),
                "forward": forward,
            })

        try:
            return doc_export.export_scripts(
                current_root, resolved_items, fmt=fmt, content=content, multi_mode=multi_mode,
            )
        except UserError as err:
            msg = scrub(err)
            status = 403 if "素材目录" in msg else 400
            raise RequestError(status, msg) from err

    @contextlib.contextmanager
    def _team_errors(self):
        try:
            yield
        except team.TeamError as error:
            raise RequestError(error.status, scrub(error)) from error

    def _team_identity(self, colleague=False):
        identity = self.local_team.identity()
        if not identity["role"] or (colleague and identity["role"] != "colleague"):
            raise RequestError(403, "请先在「团队选题」里填写你的资料。" if colleague else "请先选择团队身份。")
        if colleague and (not identity["name"] or not identity["accounts"]):
            raise RequestError(403, "请先填写你的名字和负责账号。")
        return identity

    def _team_client(self, token=None):
        identity = self.local_team.identity()
        auth = identity["token"] if token is None else str(token or "")
        factory = self.team_client_factory or (lambda base, auth_token: team.TeamClient(base, auth_token))
        return factory(self.asset_base_url, auth)

    def team_config(self, owner):
        identity = self.local_team.identity()
        return {
            "identity": {"role": identity["role"], "name": identity["name"], "accounts": identity["accounts"]},
            "siteConfigured": bool(self.asset_base_url),
            "leaderUrl": (self.asset_base_url + "/team/") if self.asset_base_url else "",
        }

    def team_names(self, owner):
        with self._team_errors():
            return self._team_client(token="").config()

    def team_choose_colleague(self, owner, body):
        name = str(body.get("name") or "").strip()
        accounts = body.get("accounts")
        saved = self.local_team.saved_colleague()
        with self._team_errors():
            if saved["colleagueId"] and saved["resumeKey"]:
                session = self._team_client(token="").colleague_session(
                    name, accounts, colleague_id=saved["colleagueId"], resume_key=saved["resumeKey"],
                )
            elif saved["resumeToken"]:
                session = self._team_client(token="").colleague_session(
                    name, accounts, colleague_id=saved["colleagueId"], resume_token=saved["resumeToken"],
                )
            else:
                session = self._team_client(token="").colleague_session(name, accounts)
            if saved["name"] and saved["name"] != session["name"]:
                self.local_team.rename_owner(saved["name"], session["name"])
            self.local_team.reconcile_accounts(session["name"], session["accounts"])
            self.local_team.save_identity(
                "colleague", session["name"], session["token"], session["accounts"],
                colleague_id=session.get("colleagueId", ""),
                resume_key=session.get("resumeKey") or saved["resumeKey"],
            )
        return self.team_config(owner)

    def team_update_profile(self, owner, body):
        self._team_identity(colleague=True)
        with self._team_errors():
            session = self._team_client().update_profile(body.get("name"), body.get("accounts"))
            identity = self.local_team.identity()
            self.local_team.rename_owner(identity["name"], session["name"])
            self.local_team.reconcile_accounts(session["name"], session["accounts"])
            self.local_team.save_identity(
                "colleague", session["name"], identity["token"], session["accounts"],
                colleague_id=session.get("colleagueId") or identity.get("colleagueId", ""),
                resume_key=session.get("resumeKey", ""),
            )
        return self.team_config(owner)

    def team_choose_leader(self, owner):
        identity = self.local_team.identity()
        saved = self.local_team.saved_colleague()
        if identity["role"] == "colleague":
            cid = str(identity.get("colleagueId") or saved.get("colleagueId") or "")
            rk = saved["resumeKey"] if (cid and saved.get("colleagueId") == cid) else ""
            if not rk and identity["token"]:
                try:
                    res = self._team_client().request("/api/team/session/resume-key", data={}) or {}
                except (team.TeamError, RequestError):
                    res = {}
                rk = str(res.get("resumeKey") or "")
                cid = str(res.get("colleagueId") or cid)
                if not rk:
                    self.local_team.save_colleague_backup(
                        cid, identity["name"], identity["accounts"],
                        resume_key="", resume_token=identity["token"],
                    )
                    self.local_team.save_identity("leader", "领导", "")
                    return self.team_config(owner)
            if cid:
                self.local_team.save_colleague_backup(
                    cid, identity["name"], identity["accounts"],
                    resume_key=rk, resume_token="",
                )
            if identity["token"]:
                try:
                    self._team_client().request("/api/team/session/revoke", data={})
                except (team.TeamError, RequestError):
                    pass
        self.local_team.save_identity("leader", "领导", "")
        return self.team_config(owner)

    def team_clear_identity(self, owner):
        identity = self.local_team.identity()
        if identity["role"] == "colleague" and identity["token"]:
            try:
                self._team_client().request("/api/team/session/revoke", data={})
            except (team.TeamError, RequestError):
                pass
        self.local_team.clear_identity()
        return self.team_config(owner)

    def team_add_preselection(self, owner, body):
        identity = self._team_identity(colleague=True)
        work = body.get("work")
        radar_folder = storage.normalize_radar_rel(self.material_dir(), body.get("radarFolder"))
        if not radar_folder:
            job_id = str(body.get("jobId") or "")
            if not job_id:
                raise RequestError(400, "缺少这次结果的编号，请刷新后再试。")
            radar_folder = self.prepare_job_context(owner, job_id)["rel_folder"]
        account = str(body.get("account") or identity["accounts"][0])
        with self._team_errors():
            added, item = self.local_team.add(identity["name"], work, radar_folder, account)
        return {"added": added, "item": item, "radarFolder": radar_folder}

    def team_update_preselection(self, owner, body):
        identity = self._team_identity(colleague=True)
        work_id = str(body.get("workId") or "")
        with self._team_errors():
            item = self.local_team.update(identity["name"], work_id, account=body.get("account"))
        return {"item": item}

    def team_remove_preselection(self, owner, body):
        identity = self._team_identity(colleague=True)
        with self._team_errors():
            removed = self.local_team.remove(identity["name"], str(body.get("workId") or ""))
        return {"removed": removed}

    def _team_task_row(self, root, item):
        work_id = str((item.get("work") or {}).get("id") or "")
        return self._team_find_work_row(root, work_id, item.get("radarFolder") or "")

    @staticmethod
    def _team_existing_file(root, rel_path):
        if not rel_path:
            return ""
        try:
            resolved = storage.resolve_material_path(root, rel_path, forbid_symlink=True)
            storage.ensure_not_private_path(resolved)
            return str(rel_path) if resolved.is_file() else ""
        except (UserError, OSError, ValueError, TypeError):
            return ""

    def _team_find_work_row(self, root, work_id, radar_folder=""):
        if not work_id:
            return None
        store = self.task_store(material_root=root)
        if radar_folder:
            try:
                exact = store.get(work_id, radar_folder=radar_folder)
                if exact:
                    return exact
            except (UserError, OSError, ValueError):
                pass
        try:
            matches = store.find_by_work_id(work_id)
        except (UserError, OSError, ValueError):
            return None
        if not matches:
            return None
        def rank(row):
            files = row.get("结果文件") or {}
            has_video = bool(self._team_existing_file(root, files.get("视频")))
            has_script = bool(self._team_existing_file(root, files.get("普通话稿")) or self._team_existing_file(root, files.get("粤语逐字稿")))
            return (1 if has_video else 0, 1 if has_script else 0, str(row.get("更新时间") or ""))
        return max(matches, key=rank)

    def _team_attach_local_media(self, owner, root, target, row, *, keep_script=False):
        files = (row or {}).get("结果文件") or {}
        video_rel = self._team_existing_file(root, files.get("视频"))
        script_rel = self._team_existing_file(root, files.get("普通话稿")) or self._team_existing_file(root, files.get("粤语逐字稿"))
        frame_rel = self._team_existing_file(root, files.get("视频画面")) if video_rel else ""
        if row:
            target["taskKey"] = str(row.get("任务键") or "")
        else:
            target.setdefault("taskKey", "")
        target["hasVideo"] = bool(video_rel)
        target["hasScript"] = bool((keep_script and target.get("hasScript")) or script_rel)
        target["framePath"] = frame_rel
        target["frameUrl"] = ""
        if frame_rel:
            with self.lock:
                try:
                    checked = self._checked_media_path(root, frame_rel, "frame")
                    target["frameUrl"] = self._issue_media_url(owner, root, checked, "frame")
                except (UserError, RequestError, OSError):
                    pass

    def sync_team_uploads(self):
        identity = self.local_team.identity()
        if identity["role"] != "colleague":
            return
        root = self.material_dir()
        for item in self.local_team.list(identity["name"]):
            if item.get("uploadStatus") not in ("queued", "processing"):
                continue
            work_id = str((item.get("work") or {}).get("id") or "")
            row = self._team_task_row(root, item)
            if not isinstance(row, dict):
                continue
            step = str(row.get("步骤") or "")
            if step == "done":
                self._start_team_upload(identity["name"], work_id)
            elif step in storage.ACTIVE_TASK_STATES:
                self.local_team.mark(identity["name"], work_id, "processing")
            elif step in ("failed", "interrupted", "paused", "skipped"):
                message = str(row.get("失败原因") or "下载或出稿没有完成，请重试。")
                self.local_team.mark(identity["name"], work_id, "failed", message, "download")

    def team_preselection(self, owner):
        identity = self._team_identity(colleague=True)
        self.sync_team_uploads()
        root = self.material_dir()
        rows = self.local_team.list(identity["name"])
        remote = {}
        if rows:
            try:
                remote = self._team_client().check_works([str((item.get("work") or {}).get("id") or "") for item in rows])
            except team.TeamError as error:
                remote = {
                    str((item.get("work") or {}).get("id") or ""): {"state": "unknown", "message": str(error)}
                    for item in rows
                }
        for item in rows:
            work_id = str((item.get("work") or {}).get("id") or "")
            raw_account = str(item.get("account") or "")
            if item.get("uploadStatus") not in ("uploading", "submitted") and raw_account not in identity["accounts"]:
                item["account"] = identity["accounts"][0]
            else:
                item["account"] = raw_account or identity["accounts"][0]
            row = self._team_find_work_row(root, work_id, item.get("radarFolder") or "")
            if row:
                item["taskStep"] = str(row.get("步骤") or "")
                item["taskError"] = str(row.get("失败原因") or "")
            self._team_attach_local_media(owner, root, item, row)
            item["remote"] = remote.get(work_id) or {"state": "unknown", "message": ""}
        return {"items": rows, "pendingUpload": sum(
            1 for item in rows if item.get("uploadStatus") in ("ready", "failed", "queued", "processing", "uploading")
        )}

    def team_begin_uploads(self, owner, body):
        identity = self._team_identity(colleague=True)
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            raise RequestError(400, "请选择要上传的预选视频。")
        with self._team_errors():
            statuses = self._team_client().check_works(ids)
            blocked = [status for status in statuses.values() if status.get("state") != "available"]
            if blocked:
                raise team.TeamError(409, str(blocked[0].get("message") or "这条已经交过。"))
            items = self.local_team.begin(identity["name"], ids)
        self.sync_team_uploads()
        return {"items": items}

    def team_submissions(self, owner):
        identity = self._team_identity(colleague=True)
        with self._team_errors():
            result = self._team_client().records()
        root = self.material_dir()
        for record in result.get("records") or []:
            if not isinstance(record, dict):
                continue
            work_id = str((record.get("work") or {}).get("id") or "")
            local_item = self.local_team.get(identity["name"], work_id) if work_id else None
            radar_folder = str((local_item or {}).get("radarFolder") or record.get("radarFolder") or "")
            row = self._team_find_work_row(root, work_id, radar_folder) if work_id else None
            if row and not radar_folder:
                radar_folder = str(row.get("所属雷达文件夹") or "")
            self._team_attach_local_media(owner, root, record, row, keep_script=bool(record.get("hasScript")))
            if radar_folder:
                record["radarFolder"] = radar_folder
        return result

    def team_submission_script(self, owner, body):
        self._team_identity(colleague=True)
        submission_id = str(body.get("submissionId") or body.get("id") or "")
        if not submission_id:
            raise RequestError(400, "缺少提交编号。")
        with self._team_errors():
            result = self._team_client().record(submission_id)
        record = result.get("record") if isinstance(result, dict) else None
        if not isinstance(record, dict):
            raise RequestError(502, "公共电脑返回的口播稿无法识别。")
        return {"script": str(record.get("script") or "")}

    def _start_team_upload(self, owner_name, work_id):
        key = (owner_name, work_id)
        with self.team_upload_lock:
            current = self.team_upload_jobs.get(key)
            if current and current.is_alive():
                return
            item = self.local_team.get(owner_name, work_id)
            if not item or item.get("uploadStatus") not in ("queued", "processing"):
                return
            self.local_team.mark(owner_name, work_id, "uploading")
            thread = threading.Thread(
                target=self._team_upload_worker, args=(owner_name, work_id),
                name="team-topic-upload", daemon=True,
            )
            self.team_upload_jobs[key] = thread
            thread.start()

    def _team_ready_payload(self, owner_name, work_id):
        item = self.local_team.get(owner_name, work_id)
        if not item:
            raise team.TeamError(404, "这条作品已不在预选里。")
        root = self.material_dir()
        row = self._team_task_row(root, item)
        if not isinstance(row, dict) or row.get("步骤") != "done":
            raise team.TeamError(409, "视频和口播稿还没齐，齐了才会上传。", "not_ready")
        files = row.get("结果文件") or {}
        video_rel = files.get("视频")
        script_rel = files.get("普通话稿") or files.get("粤语逐字稿")
        if not video_rel or not script_rel:
            raise team.TeamError(409, "还缺成品口播稿，请先在下载队列完成出稿。", "script_missing")
        try:
            video_path = storage.resolve_material_path(root, video_rel)
            script_path = storage.resolve_material_path(root, script_rel)
            storage.ensure_not_private_path(video_path, forbidden_dirs=(self.state_dir,))
            storage.ensure_not_private_path(script_path, forbidden_dirs=(self.state_dir,))
        except UserError as error:
            raise team.TeamError(403, scrub(error)) from error
        if video_path.suffix.lower() != ".mp4" or not video_path.is_file():
            raise team.TeamError(400, "只上传 MP4 视频文件。")
        if script_path.suffix.lower() != ".txt" or not script_path.is_file():
            raise team.TeamError(400, "找不到成品口播稿。")
        video_size = video_path.stat().st_size
        if not 0 < video_size <= team.MAX_VIDEO_BYTES:
            raise team.TeamError(413, "单个视频不能超过 1GB。", "video_too_large")
        if script_path.stat().st_size > team.MAX_SCRIPT_BYTES:
            raise team.TeamError(400, "口播稿过大，不能上传。")
        script = script_path.read_text(encoding="utf-8")
        if not script.strip():
            raise team.TeamError(400, "口播稿为空，不能上传。")
        cover = ""
        for key in ("封面", "视频画面"):
            rel = files.get(key)
            if not rel:
                continue
            try:
                path = storage.resolve_material_path(root, rel)
                if path.stat().st_size > team.MAX_COVER_BYTES:
                    continue
                raw = path.read_bytes()
            except (UserError, OSError):
                continue
            if raw.startswith(b"\xff\xd8\xff"):
                cover = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
                break
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                cover = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
                break
        identity = self.local_team.identity()
        raw_account = str(item.get("account") or "")
        account = raw_account if raw_account in identity["accounts"] else identity["accounts"][0]
        return item, video_path, {
            "work": item["work"],
            "account": account,
            "title": item.get("title") or "",
            "note": item.get("note") or "",
            "script": script,
            "videoSize": video_size,
            "cover": cover,
        }

    def _team_upload_worker(self, owner_name, work_id):
        try:
            identity = self.local_team.identity()
            if identity["role"] != "colleague" or identity["name"] != owner_name:
                raise team.TeamError(409, "身份已切换，请选回这位同事后重试。")
            item, video_path, metadata = self._team_ready_payload(owner_name, work_id)
            record = self._team_client(identity["token"]).submit(metadata, video_path)
            self.local_team.mark(
                owner_name, work_id, "submitted",
                submission_id=record["id"],
                account=str(record.get("account") or metadata["account"]),
            )
        except Exception as error:
            if isinstance(error, team.TeamError):
                message = scrub(error)
                code = error.code
            else:
                message = f"上传失败（{type(error).__name__}），请重试。"
                code = ""
            stage = "download" if code in ("not_ready", "script_missing") else "upload"
            self.local_team.mark(owner_name, work_id, "failed", message, stage)
        finally:
            with self.team_upload_lock:
                self.team_upload_jobs.pop((owner_name, work_id), None)

    def close(self):
        with self.lock:
            self.closing = True
            pending = [
                job for job in (
                    *self.jobs.values(), *self.account_jobs.values(),
                    *self.setups.values(), *self.batch_jobs.values(),
                    *self.asr_repairs.values(),
                )
                if not job.done.is_set()
            ]
            if self.update_job and not self.update_job.done.is_set():
                pending.append(self.update_job)
        for job in pending:
            job.cancelled.set()
        for job in pending:
            job.done.wait()
        for job in self.jobs.values():
            if job.auto_download_limit > 0 and not job.session_cleaned:
                job.cancelled.set()
                if job.auto_download_batch is not None:
                    job._sync_auto_download_batch()
                    if not job.session_cleaned:
                        self._finish_auto_download(job, "batch_failed")
                else:
                    self._finish_auto_download(job, "closed")
