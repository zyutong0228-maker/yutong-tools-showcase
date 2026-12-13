"""本地批量转写：FFmpeg 提取音频 → whisper-cli 识别 → 每条视频独立输出。

- 每条视频的结果只属于它自己：单视频文件夹用固定文件名，多视频文件夹加“视频名-”前缀。
- 先写到临时目录，全部成功后再放到目标位置；最后写“识别信息.json”，它存在才算这条做完。
- 已做完的自动跳过（兼容旧版临时脚本留下的“视频名_原始识别稿.txt”），不覆盖旧稿，除非 --force。
- 支持 --limit 每次只做几条，方便分段执行；中断后重跑只做没做完的。
- 音频不上传，全部在本机处理。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .system_command import run_command
from . import language
from .manifest import RAW_INFO, RAW_SRT, RAW_TXT, DRAFT_CANTONESE, DRAFT_MANDARIN, Manifest, editing, find_manifest_for, find_output, output_path
from .paths import IS_WINDOWS, require_tool
from .util import UserError, atomic_write_json, atomic_write_text, now, say


class NoSpeechError(UserError):
    """视频里没有可识别的人声（例如纯音乐或静音）。"""

SPEEDS = {
    "slow": "后台慢慢转（电脑不卡）",
    "normal": "正常",
    "fast": "尽快转完（电脑会比较卡）",
}


def _physical_cores():
    """真正的核心数。超线程多出来的“逻辑核心”对识别没用（Intel Mac 实测 6 线程不比 4 线程快）。"""
    try:
        if sys.platform == "darwin":
            out = run_command(["sysctl", "-n", "hw.physicalcpu"], text=True, capture_output=True).stdout.strip()
            if out.isdigit():
                return int(out)
    except OSError:
        pass
    return max(1, (os.cpu_count() or 4) // 2)


def _threads(speed):
    cores = _physical_cores()
    if speed == "slow":
        return max(1, cores // 2), 15
    if speed == "fast":
        return cores, 0
    return cores, 5


def _priority(niceness):
    if IS_WINDOWS or not niceness:
        return None

    def apply():
        try:
            os.nice(niceness)
        except OSError:
            pass

    return apply


def glossary_prompt(path):
    """术语词表 → whisper 初始提示。每行一个词，# 开头是注释。"""
    if not path or not Path(path).is_file():
        return ""
    words = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            words.append(line)
    return "、".join(words)[:600]


def is_done(mp4):
    return bool(find_output(mp4, RAW_TXT) and find_output(mp4, RAW_INFO))


def collect(input_path):
    """找出要转写的视频。博主文件夹有清单时只取清单里已下载好的视频。"""
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise UserError(f"找不到：{path}")
    if path.is_file():
        if path.suffix.lower() != ".mp4":
            raise UserError("只支持 MP4 视频")
        return [path], find_manifest_for(path)
    manifest_dir = find_manifest_for(path, levels=0)
    if manifest_dir:
        manifest = Manifest.load(manifest_dir)
        videos = []
        for wid in manifest.sorted_ids("日期"):
            download = manifest.works[wid].get("下载") or {}
            # 只转验收通过的视频，坏文件、没下完的不转
            if download.get("状态") != "已完成":
                continue
            mp4 = manifest.abs(download.get("MP4"))
            if mp4 and mp4.is_file():
                videos.append(mp4)
        return videos, manifest_dir
    videos = sorted(p for p in path.rglob("*.mp4") if not any(part.startswith(".") for part in p.relative_to(path).parts))
    return videos, find_manifest_for(path)


def _work_for(manifest, mp4):
    rel = manifest.rel(mp4)
    for wid, work in manifest.works.items():
        if (work.get("下载") or {}).get("MP4") == rel:
            return wid
    return None


def _srt_time(seconds):
    ms = int(round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _run_sensevoice(engine, audio, lang, threads, niceness):
    """用 SenseVoice 识别，返回 (文本, 字幕, 语言代码, 把握)。"""
    worker = Path(__file__).resolve().parent / "sensevoice_worker.py"
    sv_lang = lang if lang in ("auto", "yue", "zh", "en", "ja", "ko") else "auto"
    env = None
    if engine.get("pythonpath"):
        env = dict(os.environ)
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(engine["pythonpath"]) + (os.pathsep + prev if prev else "")
    completed = run_command([str(engine["python"]), str(worker), str(audio), str(engine["model"]), str(engine["vad"]),
                                sv_lang, str(threads)], text=True, capture_output=True, preexec_fn=_priority(niceness), env=env)
    if completed.returncode != 0:
        raise UserError("语音识别失败（SenseVoice）：" + (completed.stderr or "").strip()[-500:])
    segments = json.loads(completed.stdout or "{}").get("segments") or []
    if not segments:
        raise NoSpeechError("没有识别出文字（可能是纯音乐或没人说话）")
    text = "\n".join(seg["text"] for seg in segments) + "\n"
    srt = "\n".join(f"{i}\n{_srt_time(seg['start'])} --> {_srt_time(seg['end'])}\n{seg['text']}\n" for i, seg in enumerate(segments, 1))
    weights = {}
    for seg in segments:
        weights[seg.get("lang") or "unknown"] = weights.get(seg.get("lang") or "unknown", 0) + len(seg["text"])
    chinese = {k: v for k, v in weights.items() if k in ("yue", "zh")}
    code = max(chinese or weights, key=(chinese or weights).get)
    total = sum(chinese.values()) or sum(weights.values()) or 1
    return text, srt, code, round((chinese or weights)[code] / total, 2)


def _run_whisper(whisper, model, audio, temp, lang, threads, niceness, prompt):
    base = temp / "out"
    command = [str(whisper), "-m", str(model), "-f", str(audio), "-l", lang, "-t", str(threads),
               "-otxt", "-osrt", "-of", str(base)]
    if prompt:
        command += ["--prompt", prompt]
    completed = run_command(command, text=True, capture_output=True, preexec_fn=_priority(niceness))
    log = (completed.stdout or "") + "\n" + (completed.stderr or "")
    if completed.returncode != 0:
        raise UserError(f"语音识别失败（退出码 {completed.returncode}）：{log.strip()[-500:]}")
    txt = base.with_suffix(".txt")
    srt = base.with_suffix(".srt")
    if not txt.is_file() or not txt.read_text(encoding="utf-8", errors="replace").strip():
        raise NoSpeechError("没有识别出文字（可能是纯音乐或没人说话）")
    code, probability = language.parse_whisper_log(log)
    if lang != "auto":
        code = lang
    return (txt.read_text(encoding="utf-8", errors="replace"),
            srt.read_text(encoding="utf-8", errors="replace") if srt.is_file() else "", code, probability)


def transcribe_one(mp4, ffmpeg, whisper, model, threads, niceness, lang, prompt, engine=None):
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="wxc-asr-") as temp:
        temp = Path(temp)
        audio = temp / "audio.wav"
        completed = run_command([
            str(ffmpeg), "-nostdin", "-loglevel", "error", "-y", "-i", str(mp4),
            "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", str(audio),
        ], text=True, capture_output=True, preexec_fn=_priority(niceness))
        if completed.returncode != 0 or not audio.is_file():
            if "does not contain any stream" in (completed.stderr or "").lower():
                raise NoSpeechError("视频没有音轨")
            raise UserError("提取音频失败：" + (completed.stderr or "").strip()[-300:] + "（视频可能没有声音或文件损坏）")
        audio_seconds = max(0.0, (audio.stat().st_size - 44) / 32000.0)
        if audio_seconds < 0.5:
            raise NoSpeechError("视频里几乎没有声音")
        if engine:
            text, srt_text, code, probability = _run_sensevoice(engine, audio, lang, threads, niceness)
            engine_name, model_name = "SenseVoice", engine["model"].name
        else:
            text, srt_text, code, probability = _run_whisper(whisper, model, audio, temp, lang, threads, niceness, prompt)
            engine_name, model_name = "Whisper", Path(model).name
        guess = language.classify(text, code, probability)
        # 结果放到目标位置：先文本和字幕，最后识别信息（它存在才算做完）。
        # 先按“识别信息”定下这条视频用固定文件名还是“视频名-”前缀，三个文件保持同一种
        info_target = output_path(mp4, RAW_INFO)
        info_target.parent.mkdir(parents=True, exist_ok=True)
        fixed = info_target.name == RAW_INFO

        def target(name):
            return info_target.parent / name if fixed else info_target.parent / f"{mp4.stem}-{name}"

        targets = {RAW_TXT: target(RAW_TXT), RAW_SRT: target(RAW_SRT)}
        for key, content in ((RAW_TXT, text), (RAW_SRT, srt_text)):
            if content:
                if targets[key].is_symlink():
                    raise UserError("文稿保存位置不能是链接文件。")
                atomic_write_text(targets[key], content)
    info = {
        "视频": mp4.name,
        "状态": "已识别",
        "完成时间": now().isoformat(),
        "用时秒": round(time.time() - started, 1),
        "音频时长秒": round(audio_seconds, 1),
        "识别引擎": engine_name,
        "Whisper语言代码": code,
        "语言代码": code,
        "语言把握": probability,
        "初步判断": guess["判断"],
        "判断依据": guess["依据"],
        "参数": {"线程": threads, "语言": lang, "术语提示": bool(prompt) and not engine, "模型": model_name},
        "说明": "原始识别稿是机器识别结果，有错字，不能直接当成品；成品是 脚本文案.txt / 粤语逐字稿.txt",
    }
    atomic_write_json(info_target, info)
    return info, targets


ENGINES = {"auto": "有 SenseVoice 就用它，否则用 Whisper", "sensevoice": "SenseVoice", "whisper": "Whisper"}


def pick_engine(choice="auto"):
    """选识别引擎。SenseVoice 在 Intel Mac 上实测比 Whisper 快 7～10 倍，粤语写成粤语字，默认优先。"""
    from .paths import find_sensevoice

    if choice not in ENGINES:
        raise UserError("识别引擎只能选 auto、sensevoice、whisper")
    if choice == "whisper":
        return None
    found = find_sensevoice()
    if choice == "sensevoice" and not found:
        raise UserError("没找到 SenseVoice（需要 微信视频号工具/工具依赖/asr-venv 和 asr-models）")
    return found


def run(input_path, speed="normal", lang="auto", force=False, limit=0, glossary=None, engine_choice="auto"):
    if speed not in SPEEDS:
        raise UserError("速度只能选 slow、normal、fast")
    ffmpeg = require_tool("ffmpeg")
    engine = pick_engine(engine_choice)
    whisper = model = None
    if not engine:
        whisper = require_tool("whisper")
        model = require_tool("model")
        if model.name.endswith(".en.bin") or ".en." in model.name:
            raise UserError("这是只认英文的模型，不能识别中文。请换多语模型，例如 ggml-large-v3-turbo-q5_0.bin")
    videos, manifest_dir = collect(input_path)
    if not videos:
        raise UserError("没有找到可以转写的 MP4。博主文件夹有清单时，只转写已经下载好并通过验收的视频")
    threads, niceness = _threads(speed)
    prompt = glossary_prompt(glossary) if glossary else ""
    results, skipped, failures = [], [], []
    processed = 0
    for index, mp4 in enumerate(videos, 1):
        if is_done(mp4) and not force:
            skipped.append(mp4.name)
            continue
        if limit and processed >= limit:
            break
        processed += 1
        say(f"[{index}/{len(videos)}] 正在转写：{mp4.name}")
        try:
            info, targets = transcribe_one(mp4, ffmpeg, whisper, model, threads, niceness, lang, prompt, engine)
            entry = {
                "视频": str(mp4),
                "初步判断": info["初步判断"],
                "判断依据": info["判断依据"],
                "用时秒": info["用时秒"],
                "原始识别稿": str(targets[RAW_TXT]),
                "普通话稿保存到": str(output_path(mp4, DRAFT_MANDARIN)),
                "粤语逐字稿保存到": str(output_path(mp4, DRAFT_CANTONESE)),
            }
            results.append(entry)
            status = "已识别"
            error = None
        except UserError as exc:
            failures.append({"视频": str(mp4), "原因": str(exc)})
            info, status, error = None, "失败", str(exc)
        if manifest_dir:
            with editing(manifest_dir) as manifest:
                wid = _work_for(manifest, mp4)
                if wid:
                    transcript = manifest.works[wid].setdefault("转写", {})
                    transcript["状态"] = status
                    if info:
                        transcript["语言"] = info["初步判断"]
                        transcript["语言依据"] = info["判断依据"]
                        transcript.pop("失败原因", None)
                    else:
                        transcript["失败原因"] = error
                    manifest.refresh_files()
    remaining = [v.name for v in videos if not is_done(v) and str(v) not in {f["视频"] for f in failures}]
    summary = {
        "视频总数": len(videos),
        "本次完成": len(results),
        "已做过跳过": len(skipped),
        "失败": failures,
        "还没做": len(remaining),
        "速度": SPEEDS[speed],
        "识别引擎": "SenseVoice" if engine else "Whisper",
        "线程": threads,
        "本次结果": results,
    }
    if remaining:
        summary["下一步"] = f"还有 {len(remaining)} 条没转，再运行同一条命令会接着做，已做完的自动跳过"
    langs = {}
    for item in results:
        langs[item["初步判断"]] = langs.get(item["初步判断"], 0) + 1
    summary["语言初判"] = langs
    return summary


LANGUAGE_CHOICES = ["普通话", "粤语", "混合", "其他"]


def set_language(mp4, value, reason=""):
    """AI 读稿或用户确认后，记下这条视频的实际语言（覆盖程序初判）。"""
    if value not in LANGUAGE_CHOICES:
        raise UserError("语言只能填：" + "、".join(LANGUAGE_CHOICES))
    mp4 = Path(mp4).expanduser().resolve()
    info_path = find_output(mp4, RAW_INFO)
    if not info_path:
        raise UserError("这条视频还没识别，先运行 transcribe run")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    info["确认语言"] = value
    info["确认依据"] = reason or "AI 读稿判断"
    atomic_write_json(info_path, info)
    folder = find_manifest_for(mp4)
    if folder:
        with editing(folder) as manifest:
            wid = _work_for(manifest, mp4)
            if wid:
                transcript = manifest.works[wid].setdefault("转写", {})
                transcript["语言"] = value
                transcript["语言依据"] = info["确认依据"]
    return {"视频": mp4.name, "语言": value, "依据": info["确认依据"]}


def pending_drafts(input_path):
    """列出已识别、但还没写成品文稿的视频，给 AI 整理用。"""
    videos, _ = collect(input_path)
    items = []
    for mp4 in videos:
        raw = find_output(mp4, RAW_TXT)
        if not raw:
            continue
        info_path = find_output(mp4, RAW_INFO)
        info = {}
        if info_path:
            try:
                info = json.loads(info_path.read_text(encoding="utf-8"))
            except ValueError:
                info = {}
        mandarin = find_output(mp4, DRAFT_MANDARIN)
        cantonese = find_output(mp4, DRAFT_CANTONESE)
        items.append({
            "视频": str(mp4),
            "原始识别稿": str(raw),
            "初步判断": info.get("初步判断") or info.get("Whisper语言代码") or "未知",
            "已确认语言": info.get("确认语言"),
            "已有普通话稿": str(mandarin) if mandarin else None,
            "已有粤语逐字稿": str(cantonese) if cantonese else None,
            "普通话稿保存到": str(output_path(mp4, DRAFT_MANDARIN)),
            "粤语逐字稿保存到": str(output_path(mp4, DRAFT_CANTONESE)),
        })
    return {"已识别视频": len(items), "明细": items}
