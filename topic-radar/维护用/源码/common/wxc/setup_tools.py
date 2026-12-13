"""第一次使用时自动准备工具：视频号下载器、FFmpeg、SenseVoice 语音识别。

- 按这台电脑的系统和芯片挑对应版本，放在 ~/.wx-channels/tools/，不碰工作目录。
- 每个下载的文件都核对 SHA-256 指纹，对不上就丢弃。所以连不上 GitHub 时可以安全地改用镜像。
- 已经有的跳过；装好后记进 tools.json，以后自动找到。
"""

import codecs
import hashlib
import importlib
import os
import platform
import queue
import select
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from .system_command import decode_windows_output, run_command, windows_process_options
from .paths import IS_LINUX, IS_MACOS, IS_WINDOWS, SENSEVOICE_MODEL_NAME, find_sensevoice, find_tool, host_architecture, runtime_dir, save_tools
from .util import UserError, say

# 先直连 GitHub，连不上再走镜像。镜像下来的文件同样核对指纹，被改过就不用。
MIRRORS = ["", "https://ghfast.top/", "https://gh-proxy.com/"]
PIP_INDEXES = [None, "https://pypi.tuna.tsinghua.edu.cn/simple", "https://mirrors.aliyun.com/pypi/simple/"]

DOWNLOADER_VERSION = "v261123"
_RELEASE = f"https://github.com/ltaoo/wx_channels_download/releases/download/{DOWNLOADER_VERSION}/"
# 指纹来自官方发布页（wx_video_download_v261123_checksums.txt）
DOWNLOADER_ASSETS = {
    ("macos", "x86_64"): ("wx_video_download_v261123_darwin_x86_64.zip", "d721c882631eb96a92c1bf13546f91196643a49575788cfa53f48510b77a2296"),
    ("macos", "arm64"): ("wx_video_download_v261123_darwin_arm64.zip", "8a110cd95f3eb36d12a9820d04fe0e63722662ddd097973bfb547f9589c2013a"),
    ("windows", "x86_64"): ("wx_video_download_v261123_windows_x86_64.zip", "f8cdaefafa43f660d5af8609be6fef0ecad097bc353b3c2fd8682113058fb47d"),
    ("windows", "arm64"): ("wx_video_download_v261123_windows_arm64.zip", "0c0d0942ec522249f626ec90f1dbb866217f580debdc02452b0f04ff63c6d694"),
    ("linux", "x86_64"): ("wx_video_download_v261123_linux_x86_64.tar.gz", "5bdc9fef622f5d3abc3fe16b65e8fb300fa217a9d447a590a6bfb7e9e338adae"),
    ("linux", "arm64"): ("wx_video_download_v261123_linux_arm64.tar.gz", "f463bfc3c179a28f9555dfe0713efb9d0e3bd25964f845dcb26d3495b0a25f0f"),
}

_ASR_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
SENSEVOICE_ARCHIVE = f"{SENSEVOICE_MODEL_NAME}.tar.bz2"
SENSEVOICE_ARCHIVE_SHA256 = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
SENSEVOICE_FILES = {  # 解压后核对这两个文件
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}
VAD_FILE = ("silero_vad.onnx", "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6")


def platform_key():
    system = "windows" if IS_WINDOWS else "macos" if IS_MACOS else "linux" if IS_LINUX else sys.platform
    return system, host_architecture()


def tools_root():
    path = runtime_dir() / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_cancelled(cancel):
    if cancel is None:
        return False
    return bool(cancel.is_set() if hasattr(cancel, "is_set") else cancel())


def _report(on_progress, payload):
    if on_progress:
        on_progress(payload)


def _download(full, temp, *, on_progress=None, cancel=None, timeout=60, source_label=""):
    """分块流式下载，实时汇报进度并支持随时取消；测试可直接替换此函数。"""
    request = urllib.request.Request(full, headers={"User-Agent": "wxc-setup"})
    with urllib.request.urlopen(request, timeout=timeout) as response, open(temp, "wb") as out:
        raw_len = response.headers.get("Content-Length") or ""
        total = int(raw_len) if raw_len.isascii() and raw_len.isdigit() else 0
        downloaded = 0
        last_reported_at = 0.0
        last_reported_bytes = 0
        _report(on_progress, {
            "phase": "downloading",
            "downloaded": 0,
            "total": total,
            "percent": 0 if total else None,
            "source": source_label,
        })
        while True:
            if _is_cancelled(cancel):
                raise UserError("安装已取消")
            chunk = response.read(65536)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            now_mono = time.monotonic()
            if on_progress and (
                now_mono - last_reported_at >= 0.15
                or downloaded - last_reported_bytes >= 262144
                or (total and downloaded >= total)
            ):
                pct = min(100, int(downloaded * 100 / total)) if total else None
                _report(on_progress, {
                    "phase": "downloading",
                    "downloaded": downloaded,
                    "total": total,
                    "percent": pct,
                    "source": source_label,
                })
                last_reported_at = now_mono
                last_reported_bytes = downloaded
        if _is_cancelled(cancel):
            raise UserError("安装已取消")
        if on_progress:
            _report(on_progress, {
                "phase": "downloading",
                "downloaded": downloaded,
                "total": total or downloaded,
                "percent": 100,
                "source": source_label,
            })


def _mirror_label(mirror):
    if not mirror:
        return "GitHub 官方"
    if "ghfast.top" in mirror:
        return "国内镜像 1"
    if "gh-proxy.com" in mirror:
        return "国内镜像 2"
    return "国内镜像"


def fetch(url, target, expected=None, label="", *, extra_urls=None, on_progress=None, cancel=None):
    """下载到 target。extra_urls 优先，expected 给了就核对指纹；失败或指纹不对时自动换下一个源。"""
    candidates = []
    for entry in extra_urls or ():
        if isinstance(entry, (tuple, list)):
            cand_url = str(entry[0] or "").strip()
            cand_label = str(entry[1] or "备用源") if len(entry) > 1 else "备用源"
            cand_timeout = int(entry[2]) if len(entry) > 2 else 8
        else:
            cand_url, cand_label, cand_timeout = str(entry or "").strip(), "备用源", 8
        if urlsplit(cand_url).scheme in ("http", "https"):
            candidates.append((cand_url, cand_label, cand_timeout))

    for mirror in (MIRRORS if url.startswith("https://github.com/") else [""]):
        candidates.append((mirror + url, _mirror_label(mirror), 60))

    errors = []
    for full, source_label, source_timeout in candidates:
        if _is_cancelled(cancel):
            raise UserError("安装已取消")
        temp = Path(str(target) + ".part")
        temp.unlink(missing_ok=True)
        try:
            say(f"正在下载{label}（{source_label}）……")
            _download(full, temp, on_progress=on_progress, cancel=cancel,
                      timeout=source_timeout, source_label=source_label)
            if expected and sha256(temp) != expected:
                errors.append(f"{source_label}（{full}）：文件指纹对不上，已丢弃")
                temp.unlink(missing_ok=True)
                continue
            os.replace(temp, target)
            return target
        except UserError:
            temp.unlink(missing_ok=True)
            raise
        except Exception as error:  # noqa: BLE001
            errors.append(f"{source_label}（{full}）：{type(error).__name__} {error}")
            temp.unlink(missing_ok=True)
    raise UserError(f"{label}下载失败，试过全部下载源都不行。请检查网络后再试。\n" + "\n".join(errors[-3:]))


def _extract(archive, target):
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    if str(archive).lower().endswith((".zip", ".whl")):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                if not (root / member).resolve().is_relative_to(root):
                    raise UserError("压缩包里有不安全的路径，已停止")
            zf.extractall(target)
    else:
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if not (root / member.name).resolve().is_relative_to(root):
                    raise UserError("压缩包里有不安全的路径，已停止")
            tf.extractall(target)


# ---------------- 视频号下载器 ----------------

def install_downloader(force=False, *, asset_base_url="", on_progress=None, cancel=None):
    found, _ = find_tool("downloader")
    if found and found.is_file() and not force:
        return {"下载器": "已有，跳过", "下载器路径": str(found)}
    key = platform_key()
    if key not in DOWNLOADER_ASSETS:
        raise UserError(f"视频号下载器没有这类电脑（{key[0]} {key[1]}）的版本")
    name, digest = DOWNLOADER_ASSETS[key]
    extra_urls = []
    base = str(asset_base_url or "").strip().rstrip("/")
    if base and urlsplit(base).scheme in ("http", "https"):
        extra_urls.append((f"{base}/assets/downloader/{name}", "公司内网下载页", 8))
    folder = tools_root() / "downloader"
    with tempfile.TemporaryDirectory() as temp:
        archive = fetch(
            _RELEASE + name,
            Path(temp) / name,
            digest,
            "视频号下载器",
            extra_urls=extra_urls,
            on_progress=on_progress,
            cancel=cancel,
        )
        _report(on_progress, {"phase": "installing", "percent": 100, "detail": "指纹核对一致，正在解压…"})
        if folder.exists():
            shutil.rmtree(folder)
        _extract(archive, folder)
    exe_name = "wx_video_download.exe" if IS_WINDOWS else "wx_video_download"
    exe = next((p for p in folder.rglob(exe_name) if p.is_file()), None)
    if not exe:
        raise UserError("下载器安装包里没找到程序文件")
    if not IS_WINDOWS:
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if IS_MACOS:
        run_command(["xattr", "-dr", "com.apple.quarantine", str(folder)], capture_output=True)
    save_tools({"downloader": exe})
    return {"下载器": f"已安装 {DOWNLOADER_VERSION}（{key[0]} {key[1]}）", "下载器路径": str(exe)}


# ---------------- Python 小环境（FFmpeg 和 SenseVoice 共用） ----------------

def _venv():
    base = runtime_dir() / "sensevoice"
    venv = base / "asr-venv"
    python = venv / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
    if not python.is_file():
        say("正在准备转文字用的小环境……")
        base.mkdir(parents=True, exist_ok=True)
        completed = run_command([sys.executable, "-m", "venv", str(venv)], capture_output=True, text=True)
        if completed.returncode != 0 or not python.is_file():
            hint = "（Linux 上可能要先装 python3-venv）" if IS_LINUX else ""
            raise UserError("建 Python 小环境失败" + hint + "：" + (completed.stderr or "").strip()[-300:])
    return python


def _pip_install(python, packages):
    errors = []
    for index in PIP_INDEXES:
        command = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-q", *packages]
        if index:
            command += ["-i", index]
        say("正在安装 " + "、".join(packages) + ("（国内镜像）" if index else "") + "……")
        completed = run_command(command, capture_output=True, text=True)
        if completed.returncode == 0:
            return
        errors.append((completed.stderr or completed.stdout or "").strip()[-300:])
    raise UserError("安装 " + "、".join(packages) + " 失败，请检查网络后再试：" + errors[-1])


# ---------------- FFmpeg ----------------

def install_ffmpeg_from_wheel(asset_base_url="", *, ffmpeg_assets=None, on_progress=None, cancel=None, force=False):
    """按平台下载核对指纹后的独立 FFmpeg（优先公司内网下载页，失败回退 PyPI），用于启动包内工具缺失/损坏时补装。"""
    found, _ = find_tool("ffmpeg")
    if found and found.is_file() and not force:
        return {"FFmpeg": "已有，跳过", "FFmpeg路径": str(found)}
    key = platform_key()
    plat_name = {("macos", "arm64"): "mac-arm64", ("macos", "x86_64"): "mac-x86_64", ("windows", "x86_64"): "windows"}.get(key)
    if not plat_name or not ffmpeg_assets or plat_name not in ffmpeg_assets:
        return install_ffmpeg(force=force)
    whl_name, whl_url, whl_sha = ffmpeg_assets[plat_name]
    extra_urls = []
    base = str(asset_base_url or "").strip().rstrip("/")
    if base and urlsplit(base).scheme in ("http", "https"):
        extra_urls.append((f"{base}/assets/ffmpeg/{whl_name}", "公司内网下载页", 8))
    folder = tools_root() / "ffmpeg"
    with tempfile.TemporaryDirectory() as temp:
        whl_path = fetch(
            whl_url,
            Path(temp) / whl_name,
            whl_sha,
            "FFmpeg",
            extra_urls=extra_urls,
            on_progress=on_progress,
            cancel=cancel,
        )
        _report(on_progress, {"phase": "installing", "percent": 100, "detail": "指纹核对一致，正在提取 FFmpeg…"})
        with zipfile.ZipFile(whl_path, "r") as zf:
            candidates = [
                info for info in zf.infolist()
                if not info.is_dir()
                and "imageio_ffmpeg/binaries/" in info.filename.replace("\\", "/")
                and Path(info.filename).name.lower().startswith("ffmpeg")
            ]
            if not candidates:
                raise UserError("FFmpeg 安装包里找不到程序文件")
            data = zf.read(candidates[0].filename)
        folder.mkdir(parents=True, exist_ok=True)
        exe_name = "ffmpeg.exe" if IS_WINDOWS else "ffmpeg"
        exe = folder / exe_name
        tmp_exe = folder / (exe_name + ".part")
        tmp_exe.write_bytes(data)
        if not IS_WINDOWS:
            tmp_exe.chmod(0o755)
        os.replace(tmp_exe, exe)
        if IS_MACOS:
            run_command(["xattr", "-dr", "com.apple.quarantine", str(folder)], capture_output=True)
    save_tools({"ffmpeg": exe})
    return {"FFmpeg": "已安装", "FFmpeg路径": str(exe)}


def install_ffmpeg(force=False):
    found, _ = find_tool("ffmpeg")
    if found and found.is_file() and not force:
        return {"FFmpeg": "已有，跳过", "FFmpeg路径": str(found)}
    python = _venv()
    _pip_install(python, ["imageio-ffmpeg"])
    completed = run_command([str(python), "-c", "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"],
                               capture_output=True, text=True)
    exe = Path((completed.stdout or "").strip())
    if completed.returncode != 0 or not exe.is_file():
        raise UserError("FFmpeg 装好了但找不到程序文件：" + (completed.stderr or "").strip()[-300:])
    save_tools({"ffmpeg": exe})
    return {"FFmpeg": "已安装", "FFmpeg路径": str(exe)}


# ---------------- SenseVoice ----------------

def _install_pinned_asr_wheels(asr_wheels, *, asset_base_url="", on_progress=None, cancel=None):
    """使用锁定 SHA-256 的 wheel 补装 sherpa-onnx 与 numpy 到 ~/.wx-channels/sensevoice/asr-libs。"""
    key = platform_key()
    plat_name = {("macos", "arm64"): "mac-arm64", ("macos", "x86_64"): "mac-x86_64", ("windows", "x86_64"): "windows"}.get(key)
    if not plat_name or not asr_wheels or plat_name not in asr_wheels:
        return False
    base = str(asset_base_url or "").strip().rstrip("/")
    lan_ok = bool(base and urlsplit(base).scheme in ("http", "https"))
    target_libs = runtime_dir() / "sensevoice" / "asr-libs"
    stage_dir = runtime_dir() / "sensevoice" / f".asr-libs-stage-{os.getpid()}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory() as temp:
            for whl_name, whl_url, whl_sha in asr_wheels[plat_name]:
                if _is_cancelled(cancel):
                    raise UserError("安装已取消")
                extra = [(f"{base}/assets/wheels/{whl_name}", "公司内网下载页", 10)] if lan_ok else None
                whl_path = fetch(
                    whl_url,
                    Path(temp) / whl_name,
                    whl_sha,
                    f"转文字组件 {whl_name}",
                    extra_urls=extra,
                    on_progress=on_progress,
                    cancel=cancel,
                )
                _extract(whl_path, stage_dir)
        if not IS_WINDOWS:
            for bin_file in stage_dir.rglob("*"):
                if bin_file.is_file() and bin_file.suffix in (".so", ".dylib"):
                    bin_file.chmod(0o755)
        if IS_MACOS:
            run_command(["xattr", "-dr", "com.apple.quarantine", str(stage_dir)], capture_output=True)
        backup_dir = target_libs.with_name("asr-libs.old")
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        if target_libs.exists():
            os.replace(target_libs, backup_dir)
        os.replace(stage_dir, target_libs)
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        return True
    except BaseException:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise


def install_sensevoice(force=False, *, asset_base_url="", asr_wheels=None, on_progress=None, cancel=None):
    from .paths import _can_load_asr_in_dir, _has_sherpa_onnx, repaired_asr_libs_dir

    if find_sensevoice() and not force:
        return {"SenseVoice": "已有，跳过"}
    has_engine = _can_load_asr_in_dir(repaired_asr_libs_dir()) or _has_sherpa_onnx()
    if not has_engine:
        if _is_cancelled(cancel):
            raise UserError("安装已取消")
        _report(on_progress, {"phase": "installing", "percent": None, "detail": "正在补装语音识别运行组件…"})
        if not _install_pinned_asr_wheels(asr_wheels, asset_base_url=asset_base_url, on_progress=on_progress, cancel=cancel):
            python = _venv()
            _pip_install(python, ["sherpa-onnx", "numpy"])
    models = runtime_dir() / "sensevoice" / "asr-models"
    models.mkdir(parents=True, exist_ok=True)
    model_dir = models / SENSEVOICE_MODEL_NAME
    base = str(asset_base_url or "").strip().rstrip("/")
    lan_ok = bool(base and urlsplit(base).scheme in ("http", "https"))
    if force or not all((model_dir / n).is_file() and sha256(model_dir / n) == h for n, h in SENSEVOICE_FILES.items()):
        extra_model_urls = [(f"{base}/assets/asr/{SENSEVOICE_ARCHIVE}", "公司内网下载页", 15)] if lan_ok else None
        with tempfile.TemporaryDirectory() as temp:
            archive = fetch(
                _ASR_RELEASE + SENSEVOICE_ARCHIVE,
                Path(temp) / SENSEVOICE_ARCHIVE,
                SENSEVOICE_ARCHIVE_SHA256,
                "语音识别模型（约 160MB）",
                extra_urls=extra_model_urls,
                on_progress=on_progress,
                cancel=cancel,
            )
            _report(on_progress, {"phase": "installing", "percent": 100, "detail": "整包指纹核对一致，正在解压并核对模型文件…"})
            if model_dir.exists():
                shutil.rmtree(model_dir)
            _extract(archive, models)
        for name, digest in SENSEVOICE_FILES.items():
            if not (model_dir / name).is_file() or sha256(model_dir / name) != digest:
                shutil.rmtree(model_dir, ignore_errors=True)
                raise UserError(f"语音识别模型的 {name} 指纹对不上，已删除。请稍后再试")
    vad = models / VAD_FILE[0]
    if force or not vad.is_file() or sha256(vad) != VAD_FILE[1]:
        extra_vad_urls = [(f"{base}/assets/asr/{VAD_FILE[0]}", "公司内网下载页", 8)] if lan_ok else None
        fetch(
            _ASR_RELEASE + VAD_FILE[0],
            vad,
            VAD_FILE[1],
            "切分语音的小模型",
            extra_urls=extra_vad_urls,
            on_progress=on_progress,
            cancel=cancel,
        )
    if not find_sensevoice():
        raise UserError("SenseVoice 装完了但没认出来，请把这段信息发给维护的人")
    return {"SenseVoice": "已安装", "SenseVoice位置": str(models.parent)}


# ---------------- Excel 组件（装进正在运行本工具的 Python） ----------------

def _pgid_alive(pgid):
    if not isinstance(pgid, int) or isinstance(pgid, bool) or pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _kill_process_tree(proc, force=False):
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        if IS_WINDOWS:
            cmd = ["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else [])
            try:
                run_command(cmd, capture_output=True, timeout=5)
                return
            except (OSError, subprocess.TimeoutExpired):
                pass
        else:
            sig = signal.SIGKILL if force else signal.SIGTERM
            try:
                os.killpg(pid, sig)
                return
            except ProcessLookupError:
                return
            except (PermissionError, OSError):
                pass
    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except OSError:
        pass


def _stop_process(proc, timeout=3, *, kill_group=False):
    if proc is None:
        return
    running = proc.poll() is None
    pid = getattr(proc, "pid", None)
    has_real_pid = isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
    group_alive = bool(kill_group and not IS_WINDOWS and has_real_pid and _pgid_alive(pid))
    if not running and not (kill_group and (IS_WINDOWS and has_real_pid or group_alive)):
        return
    if kill_group:
        _kill_process_tree(proc, force=False)
    else:
        try:
            proc.terminate()
        except OSError:
            return
    if running:
        try:
            proc.wait(timeout=timeout)
            running = False
        except subprocess.TimeoutExpired:
            running = True
        except OSError:
            running = False
    if kill_group and not IS_WINDOWS and has_real_pid and _pgid_alive(pid):
        grace_until = time.monotonic() + min(0.5, timeout)
        while time.monotonic() < grace_until and _pgid_alive(pid):
            time.sleep(0.05)
        group_alive = _pgid_alive(pid)
    else:
        group_alive = False
    if running or group_alive:
        if kill_group:
            _kill_process_tree(proc, force=True)
        else:
            try:
                proc.kill()
            except OSError:
                return
        if proc.poll() is None:
            try:
                proc.wait(timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                pass


def install_excel(force=False, *, on_progress=None, cancel=None):
    try:
        import openpyxl  # noqa: F401

        if not force:
            return {"Excel组件": "已有，跳过"}
    except ImportError:
        pass
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    errors = []
    for index in PIP_INDEXES:
        if _is_cancelled(cancel):
            raise UserError("安装已取消")
        src_label = "国内镜像" if index else "PyPI 官方"
        _report(on_progress, {
            "phase": "downloading",
            "downloaded": 0,
            "total": 0,
            "percent": None,
            "source": src_label,
            "detail": f"正在通过 {src_label} 下载 Excel 组件…",
        })
        command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--progress-bar", "off"]
        if not in_venv:
            command.append("--user")
        if index:
            command += ["-i", index]
        command.append("openpyxl")
        say("正在安装 Excel 组件" + ("（国内镜像）" if index else "") + "……")
        popen_opts = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, "errors": "replace"}
        if IS_WINDOWS:
            popen_opts.pop("text")
            popen_opts.pop("errors")
            popen_opts["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_opts["start_new_session"] = True
        proc = subprocess.Popen(command, **windows_process_options(popen_opts))
        lines = []
        installing_reported = False
        line_queue = queue.Queue()
        stop_reading = threading.Event()

        def _drain_stdout():
            try:
                stream = proc.stdout
                if stream is None:
                    return
                fd = None
                if not IS_WINDOWS:
                    try:
                        cand = stream.fileno()
                        if isinstance(cand, int) and not isinstance(cand, bool) and cand >= 0:
                            fd = cand
                    except (AttributeError, OSError, ValueError):
                        fd = None
                if fd is not None:
                    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                    buf = ""
                    while not stop_reading.is_set():
                        ready, _, _ = select.select([fd], [], [], 0.1)
                        if not ready:
                            continue
                        chunk = os.read(fd, 4096)
                        if not chunk:
                            break
                        buf += decoder.decode(chunk, False)
                        while "\n" in buf:
                            one_line, buf = buf.split("\n", 1)
                            line_queue.put(one_line)
                    tail = buf + decoder.decode(b"", True)
                    if tail:
                        line_queue.put(tail)
                else:
                    for raw_line in stream:
                        if stop_reading.is_set():
                            break
                        line_queue.put(decode_windows_output(raw_line) if IS_WINDOWS else raw_line)
            except (OSError, ValueError):
                pass
            finally:
                line_queue.put(None)

        reader = threading.Thread(target=_drain_stdout, daemon=True)
        reader.start()
        exit_seen_at = None
        cancelled = False
        try:
            while True:
                if _is_cancelled(cancel):
                    cancelled = True
                    _stop_process(proc, kill_group=True)
                    raise UserError("安装已取消")
                try:
                    raw_line = line_queue.get(timeout=0.1)
                except queue.Empty:
                    if proc.poll() is not None:
                        if exit_seen_at is None:
                            exit_seen_at = time.monotonic()
                        elif time.monotonic() - exit_seen_at >= 0.5:
                            break
                    continue
                if raw_line is None:
                    break
                line = raw_line.strip()
                if line:
                    lines.append(line)
                    lowered = line.lower()
                    if "installing collected packages" in lowered or "successfully installed" in lowered:
                        if not installing_reported:
                            installing_reported = True
                            _report(on_progress, {"phase": "installing", "detail": "下载完成，正在安装 Excel 组件…"})
                    elif not installing_reported and ("collecting " in lowered or "downloading " in lowered):
                        _report(on_progress, {
                            "phase": "downloading",
                            "downloaded": 0,
                            "total": 0,
                            "percent": None,
                            "source": src_label,
                            "detail": f"正在下载依赖（{line[:60]}）",
                        })
            while proc.poll() is None:
                if _is_cancelled(cancel):
                    cancelled = True
                    _stop_process(proc, kill_group=True)
                    raise UserError("安装已取消")
                try:
                    proc.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
            returncode = proc.poll()
            if returncode is None:
                returncode = proc.wait(timeout=3)
        finally:
            stop_reading.set()
            if cancelled or proc.poll() is None:
                _stop_process(proc, kill_group=True)
            reader.join(timeout=1)
            if proc.stdout and not reader.is_alive():
                try:
                    proc.stdout.close()
                except OSError:
                    pass
        if _is_cancelled(cancel):
            raise UserError("安装已取消")
        if returncode == 0:
            if not installing_reported:
                _report(on_progress, {"phase": "installing", "detail": "正在安装 Excel 组件…"})
            importlib.invalidate_caches()
            return {"Excel组件": "已安装"}
        errors.append("\n".join(lines)[-300:])
    raise UserError("Excel 组件安装失败：" + errors[-1])


# ---------------- 一次全装 ----------------

PARTS = ("downloader", "ffmpeg", "sensevoice", "excel")


def setup(parts=PARTS, force=False):
    """依次准备缺的工具。一样失败不影响其他几样，最后一起汇报。"""
    steps = {"downloader": install_downloader, "ffmpeg": install_ffmpeg, "sensevoice": install_sensevoice,
             "excel": install_excel}
    result, failed = {}, {}
    for part in parts:
        try:
            result.update(steps[part](force=force))
        except UserError as error:
            failed[part] = str(error)
    if failed:
        result["没装上"] = failed
    result["全部就绪"] = not failed
    result["这台电脑"] = " ".join(platform_key()) + f"（{platform.platform()}）"
    return result
