"""运行目录和本机工具位置。

每台电脑只有一个运行目录，默认 ~/.wx-channels，可用环境变量 WX_CHANNELS_RUNTIME 改。
里面放：专用证书、下载器队列数据库 data.db、上网设置备份、服务状态、日志、工具位置。
"""

import hashlib
import importlib
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .system_command import run_command
from .util import atomic_write_json, read_json

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
PLATFORM = "windows" if IS_WINDOWS else "macos" if IS_MACOS else "linux" if IS_LINUX else sys.platform

API_PORT = 2022
PROXY_PORT = 2023
# 只有自动测试会改这个地址（指向模拟的下载器），平时固定是本机 2022 端口。
API_BASE = os.environ.get("WX_CHANNELS_API_BASE", f"http://127.0.0.1:{API_PORT}")

# 旧版技能用过的运行目录名，发现后提示沿用其中的证书和队列。
LEGACY_RUNTIME_NAMES = [".channels-download-runtime", ".channels-data-runtime"]

TOOL_ENV = {
    "downloader": "WX_CHANNELS_DOWNLOADER",
    "ffmpeg": "FFMPEG",
    "ffprobe": "FFPROBE",
    "whisper": "WHISPER_CLI",
    "model": "WHISPER_MODEL",
}

TOOL_LABEL = {
    "downloader": "视频号下载器 wx_video_download",
    "ffmpeg": "FFmpeg（提取音频）",
    "ffprobe": "FFprobe（检查视频）",
    "whisper": "whisper-cli（语音转文字）",
    "model": "Whisper 多语模型",
}

_EXE = ".exe" if IS_WINDOWS else ""

# 相对于工作目录的常见位置（团队按“微信视频号工具”目录摆放时可自动找到）。
_RELATIVE_CANDIDATES = {
    "downloader": [
        f"微信视频号工具/01-按博主下载与本地转写/wx_channels_download/wx_video_download{_EXE}",
        f"wx_channels_download/wx_video_download{_EXE}",
    ],
    "ffmpeg": [f"微信视频号工具/工具依赖/bin/ffmpeg{_EXE}"],
    "ffprobe": [f"微信视频号工具/工具依赖/bin/ffprobe{_EXE}"],
    "whisper": [
        # 开了 AVX2 加速指令的版本优先（Intel Mac 实测快约一倍，文字结果基本一致）
        f"微信视频号工具/01-按博主下载与本地转写/whisper.cpp/build-avx2/bin/whisper-cli{_EXE}",
        f"微信视频号工具/01-按博主下载与本地转写/whisper.cpp/build/bin/whisper-cli{_EXE}",
        f"微信视频号工具/01-按博主下载与本地转写/whisper.cpp/build/bin/Release/whisper-cli{_EXE}",
    ],
    "model": [
        "微信视频号工具/01-按博主下载与本地转写/whisper.cpp/models/ggml-large-v3-turbo-q5_0.bin",
        "微信视频号工具/01-按博主下载与本地转写/whisper.cpp/models/ggml-large-v3-turbo.bin",
        "微信视频号工具/01-按博主下载与本地转写/whisper.cpp/models/ggml-large-v3.bin",
    ],
}

_PATH_COMMANDS = {
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "whisper": "whisper-cli",
    "downloader": "wx_video_download",
}


def runtime_dir():
    value = os.environ.get("WX_CHANNELS_RUNTIME", "").strip()
    path = Path(value).expanduser() if value else Path.home() / ".wx-channels"
    return path.resolve()


def ensure_runtime():
    path = runtime_dir()
    path.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        os.chmod(path, 0o700)
    return path


def tools_file():
    return runtime_dir() / "tools.json"


def saved_tools():
    return read_json(tools_file(), {}) or {}


def save_tools(updates):
    ensure_runtime()
    current = saved_tools()
    for key, value in updates.items():
        if value:
            current[key] = str(Path(value).expanduser().resolve())
    atomic_write_json(tools_file(), current)
    return current


def _bundled_runtime_dir():
    """查找启动包内置的 runtime 目录（仅当存在 bin/ 或 asr-models/ 时视为有效）。"""
    here = Path(__file__).resolve()
    if len(here.parents) <= 4:
        return None
    candidate = here.parents[4] / "runtime"
    if (candidate / "bin").is_dir() or (candidate / "asr-models").is_dir():
        return candidate
    return None


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _bundled_asr_manifest(bundled):
    if not bundled:
        return None
    manifest_file = bundled / "asr-manifest.json"
    if not manifest_file.is_file():
        return None
    data = read_json(manifest_file, None)
    return data if isinstance(data, dict) else None


def repaired_asr_libs_dir():
    return runtime_dir() / "sensevoice" / "asr-libs"


def _can_load_asr_in_dir(lib_dir):
    if not lib_dir or not Path(lib_dir).is_dir():
        return False
    env = dict(os.environ)
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(lib_dir) + (os.pathsep + prev if prev else "")
    try:
        res = run_command(
            [sys.executable, "-c",
             "import sherpa_onnx, numpy; assert hasattr(sherpa_onnx, 'OfflineRecognizer') and hasattr(numpy, 'ndarray')"],
            env=env, capture_output=True, text=True, timeout=15,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _has_sherpa_onnx():
    """在新子进程中实际加载校验 sherpa_onnx 与 numpy，避免受当前进程 sys.modules 缓存干扰。"""
    try:
        res = run_command(
            [sys.executable, "-c",
             "import sherpa_onnx, numpy; assert hasattr(sherpa_onnx, 'OfflineRecognizer') and hasattr(numpy, 'ndarray')"],
            capture_output=True, text=True, timeout=15,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _search_roots():
    roots = [Path.cwd()]
    roots.extend(Path.cwd().parents)
    return roots[:4]


def find_tool(name):
    """按顺序找工具：环境变量 → 启动包内置 → 已保存的位置 → 工作目录常见位置 → 系统 PATH。

    返回 (路径或 None, 来源说明)。
    """
    env_value = os.environ.get(TOOL_ENV[name], "").strip()
    if env_value:
        return Path(env_value).expanduser(), f"环境变量 {TOOL_ENV[name]}"
    bundled = _bundled_runtime_dir()
    if bundled and name in ("ffmpeg", "ffprobe"):
        candidate = bundled / "bin" / f"{name}{_EXE}"
        if candidate.is_file() and (IS_WINDOWS or os.access(candidate, os.X_OK)):
            manifest = _bundled_asr_manifest(bundled) if name == "ffmpeg" else None
            expected_sha = str((manifest or {}).get("ffmpeg_sha256") or "").strip()
            if not expected_sha or _file_sha256(candidate) == expected_sha:
                return candidate, "启动包内置"
    stored = saved_tools().get(name)
    if stored and Path(stored).is_file():
        return Path(stored), "已保存的位置"
    for root in _search_roots():
        for relative in _RELATIVE_CANDIDATES.get(name, []):
            candidate = root / relative
            if candidate.is_file():
                return candidate, "工作目录中自动找到"
    command = _PATH_COMMANDS.get(name)
    if command:
        found = shutil.which(command)
        if found:
            return Path(found), "系统 PATH"
    if name == "ffprobe":
        ffmpeg, _ = find_tool("ffmpeg")
        if ffmpeg:
            sibling = ffmpeg.with_name(f"ffprobe{_EXE}")
            if sibling.is_file():
                return sibling, "FFmpeg 同目录"
    return None, "未找到"


def tool_report(name):
    path, source = find_tool(name)
    found = bool(path and path.is_file())
    info = {
        "名称": TOOL_LABEL[name],
        "找到": found,
        "路径": str(path) if path else "",
        "来源": source,
    }
    if found:
        info["大小"] = path.stat().st_size
        if name != "model":
            info["可执行"] = IS_WINDOWS or os.access(path, os.X_OK)
    return info


def require_tool(name):
    from .util import UserError

    path, _ = find_tool(name)
    if not path or not path.is_file():
        raise UserError(f"没找到{TOOL_LABEL[name]}。请先运行 `wxc.py tools check`，按提示准备好后用 `wxc.py tools set` 记下位置")
    return path


SENSEVOICE_MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"


def find_sensevoice():
    """找 SenseVoice：优先找启动包内置模型与当前 Python 的 sherpa-onnx，再找工具依赖目录和运行目录。

    三样都齐才返回，否则返回 None（技能转写时自动改用 Whisper）。
    """
    env_value = os.environ.get("WXC_SENSEVOICE_DIR", "").strip()
    if env_value:
        bases = [Path(env_value).expanduser()]
    else:
        repaired_libs = repaired_asr_libs_dir()
        has_repaired_libs = _can_load_asr_in_dir(repaired_libs)
        has_builtin_libs = _has_sherpa_onnx()
        bundled = _bundled_runtime_dir()
        if bundled:
            model = bundled / "asr-models" / SENSEVOICE_MODEL_NAME
            vad = bundled / "asr-models" / "silero_vad.onnx"
            if ((model / "model.int8.onnx").is_file() and (model / "tokens.txt").is_file()
                    and vad.is_file() and (has_repaired_libs or has_builtin_libs)):
                manifest = _bundled_asr_manifest(bundled)
                integrity_ok = True
                if manifest:
                    model_hashes = manifest.get("sensevoice_files") or {}
                    for fname, expected in model_hashes.items():
                        if expected and _file_sha256(model / fname) != expected:
                            integrity_ok = False
                            break
                    vad_expected = str(manifest.get("vad_sha256") or "").strip()
                    if integrity_ok and vad_expected and _file_sha256(vad) != vad_expected:
                        integrity_ok = False
                if integrity_ok:
                    info = {"python": Path(sys.executable), "model": model, "vad": vad, "source": "启动包内置"}
                    if has_repaired_libs:
                        info["pythonpath"] = repaired_libs
                    return info
        if has_repaired_libs or has_builtin_libs:
            rt_models = runtime_dir() / "sensevoice" / "asr-models"
            rt_model = rt_models / SENSEVOICE_MODEL_NAME
            rt_vad = rt_models / "silero_vad.onnx"
            if (rt_model / "model.int8.onnx").is_file() and (rt_model / "tokens.txt").is_file() and rt_vad.is_file():
                info = {"python": Path(sys.executable), "model": rt_model, "vad": rt_vad, "source": "本机补装"}
                if has_repaired_libs:
                    info["pythonpath"] = repaired_libs
                return info
        bases = [root / "微信视频号工具" / "工具依赖" for root in _search_roots()]
        bases.append(runtime_dir() / "sensevoice")  # tools setup 自动安装的位置
    for base in bases:
        python = base / "asr-venv" / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
        model = base / "asr-models" / SENSEVOICE_MODEL_NAME
        vad = base / "asr-models" / "silero_vad.onnx"
        if python.is_file() and (model / "model.int8.onnx").is_file() and (model / "tokens.txt").is_file() and vad.is_file():
            return {"python": python, "model": model, "vad": vad}
    return None


def host_architecture():
    value = platform.machine().lower()
    if value in {"x86_64", "amd64", "x86-64"}:
        return "x86_64"
    if value in {"arm64", "aarch64"}:
        return "arm64"
    return value or "unknown"


def legacy_runtimes():
    found = []
    for root in _search_roots():
        for name in LEGACY_RUNTIME_NAMES:
            candidate = root / name
            if candidate.is_dir() and candidate.resolve() != runtime_dir():
                found.append({
                    "目录": str(candidate.resolve()),
                    "有证书": (candidate / "certs" / "channels-local-ca.pem").is_file(),
                    "有队列数据库": (candidate / "data.db").is_file(),
                })
    unique = {item["目录"]: item for item in found}
    return list(unique.values())
