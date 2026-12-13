"""用 ffprobe 检查视频文件：能否打开、时长、分辨率、有没有声音。"""

import json
import re
import subprocess

from .system_command import run_command
from .paths import find_tool


_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO = re.compile(r"Stream #\S+.*?Video:.*?(\d{2,5})x(\d{2,5})")


def parse_ffmpeg_info(text):
    """从 `ffmpeg -i 文件` 打印的信息里取时长、分辨率、有没有声音。"""
    duration = 0.0
    match = _DURATION.search(text or "")
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    video = _VIDEO.search(text or "")
    return {
        "时长秒": round(duration, 1),
        "宽高": f"{video.group(1)}x{video.group(2)}" if video else "",
        "有视频": bool(video),
        "有声音": "Audio:" in (text or ""),
    }


def _probe_with_ffmpeg(ffmpeg, path):
    """没有 ffprobe 时（自动安装的 FFmpeg 只带 ffmpeg），用 ffmpeg 读信息，再完整读一遍确认文件没坏。"""
    info = run_command([str(ffmpeg), "-hide_banner", "-nostdin", "-i", str(path)], text=True, capture_output=True)
    parsed = parse_ffmpeg_info(info.stderr)
    if not parsed["有视频"]:
        return {"已检查": True, "能打开": False, "原因": (info.stderr or "").strip()[-300:]}
    check = run_command([str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-i", str(path),
                            "-map", "0", "-c", "copy", "-f", "null", "-"], text=True, capture_output=True)
    broken = check.returncode != 0 or bool((check.stderr or "").strip())
    return {
        "已检查": True,
        "能打开": not broken,
        "时长秒": parsed["时长秒"],
        "宽高": parsed["宽高"],
        "有声音": parsed["有声音"],
        **({"原因": (check.stderr or "").strip()[-300:]} if broken else {}),
    }


def probe(path):
    ffprobe, _ = find_tool("ffprobe")
    if not ffprobe or not ffprobe.is_file():
        ffmpeg, _ = find_tool("ffmpeg")
        if ffmpeg and ffmpeg.is_file():
            return _probe_with_ffmpeg(ffmpeg, path)
        return {"已检查": False, "原因": "没找到 ffprobe 和 ffmpeg，只确认了文件存在"}
    completed = run_command([
        str(ffprobe), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path),
    ], text=True, capture_output=True)
    if completed.returncode != 0:
        return {"已检查": True, "能打开": False, "原因": (completed.stderr or "").strip()[:300]}
    data = json.loads(completed.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {
        "已检查": True,
        "能打开": bool(video),
        "时长秒": round(duration, 1),
        "宽高": f"{video.get('width', 0)}x{video.get('height', 0)}" if video else "",
        "有声音": audio is not None,
    }


def verify_download(path, expected_seconds=0):
    """下载验收：能打开、时长和平台记录差不多（误差 3 秒或 5% 以内）。"""
    result = probe(path)
    if not result.get("已检查"):
        # 没有 ffprobe 就没法确认视频完好，不能算通过
        result["通过"] = False
        result["说明"] = "缺少视频检查工具，暂时不能确认视频是否完好。请安装 FFmpeg 后重新检查。"
        return result
    ok = result.get("能打开", False)
    if ok and expected_seconds:
        diff = abs(result.get("时长秒", 0) - expected_seconds)
        ok = diff <= max(3, expected_seconds * 0.05)
        if not ok:
            result["说明"] = f"时长 {result.get('时长秒')} 秒，平台记录 {expected_seconds} 秒，可能没下完整"
    result["通过"] = ok
    return result
