"""工作台 C2a：选中视频按作品 ID 下载 + 本机 SenseVoice 转原始识别稿与安全打开文件。"""

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlsplit

from settings import COMMON, GUIDE_HINT

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

import polish  # noqa: E402
import storage  # noqa: E402
from wxc import download, media, paths, radar, service, transcribe  # noqa: E402
from wxc.system_command import run_command  # noqa: E402
from wxc.api import TASK_DONE, TASK_FAILED, TASK_PAUSED, Api, task_files, task_status_code, task_status_text  # noqa: E402
from wxc.manifest import MANIFEST_NAME, RAW_INFO, RAW_TXT, Manifest, editing, find_output  # noqa: E402
from wxc.util import StructuredUserError, UserError, now, scrub  # noqa: E402

FRAME_FILENAME = "视频画面.jpg"
COVER_FILENAME = "封面.jpg"
COVER_MAX_BYTES = 3 * 1024 * 1024
DOWNLOAD_LOOKUP_INTERVAL = 1.0
DEFAULT_DOWNLOAD_CONCURRENCY = 3
MAX_DOWNLOAD_CONCURRENCY = 3
SLEEP_JUMP_SECONDS = 30.0
FIRST_WECHAT_WAIT_SECONDS = 180
REPEAT_WECHAT_WAIT_SECONDS = 180
SINGLE_DOWNLOAD_TIMEOUT_SECONDS = 600
DRAFT_LANG_CHOICES = ("mandarin", "cantonese", "both", "none")
DOWNLOAD_PAGE_TIMEOUT = "等待网页响应超时，请保持工作台页面开着。"
FFMPEG_MISSING_MESSAGE = "缺少视频检查工具，已暂停。点「全部开始」会先自动补装。"
DISK_FULL_MESSAGE = "硬盘空间不够，已暂停。请换位置或清理空间后点「全部开始」。"


def recovery_failure_message(outcome):
    if outcome.get("上网设置已核对"):
        return outcome["手动处理"] + "。" + GUIDE_HINT
    return "上网设置未能核对一致。" + (outcome.get("手动处理") or service.manual_restore_hint()) + "。" + GUIDE_HINT


def sleep_detected(anchor, threshold=SLEEP_JUMP_SECONDS):
    wall, mono = anchor
    return abs((time.time() - wall) - (time.monotonic() - mono)) > threshold


def work_title(meta, work_id):
    title = str(meta.get("封面标题") or "").strip()
    if title and title != str(work_id) and not title.isdecimal():
        return title
    desc = str(meta.get("视频描述") or "").strip()
    return re.split(r"(?<=[。！？!?])|(?<=\.)\s+|[\r\n]", desc, maxsplit=1)[0].strip() or "未命名视频"


def download_failure(error):
    text = scrub(error)
    lowered = text.casefold()
    if ("ffmpeg" in lowered or "ffprobe" in lowered) and any(
        word in lowered for word in ("没找到", "找不到", "缺少", "没有", "not found", "no such file")
    ):
        return "ffmpeg_missing", FFMPEG_MISSING_MESSAGE, True
    if any(word in lowered for word in (
        "硬盘空间不足", "磁盘空间不足", "空间不够", "硬盘已满", "磁盘已满", "no space left", "not enough space", "errno 28", "os error 28",
    )):
        return "disk_full", DISK_FULL_MESSAGE, True
    return "download_failed", text, False


def _download_address_expired(error):
    text = scrub(error).casefold()
    if re.search(r"\bhttp(?:\s+error)?\s+(?:403|410)\b", text):
        return True
    return any(cue in text for cue in ("过期", "失效", "expired")) and any(
        cue in text for cue in ("地址", "链接", "签名", "url", "signature")
    )


def material_manifests(root, preferred=None):
    """按批次索引素材清单，一次扫描可供同一批多个作品查询。"""
    root = Path(root).resolve()
    folders = [Path(preferred)] if preferred else []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = sorted(name for name in subdirs if not name.startswith("."))
        if MANIFEST_NAME in files and Path(directory) not in folders:
            folders.append(Path(directory))
    manifests = []
    for folder in folders:
        try:
            manifest_path = storage.ensure_inside_material_root(root, folder / MANIFEST_NAME)
            if manifest_path.is_file():
                manifests.append(Manifest.load(folder))
        except (UserError, OSError, ValueError):
            continue
    return manifests


def find_material_video(manifests, work_id, work_meta, *, quality="standard", require_quality=False):
    result = {"ready": False, "mp4": None, "reason": "", "width_height": ""}
    for manifest in manifests:
        if str(work_id) not in manifest.works:
            continue
        try:
            checked = inspect_existing_video(
                manifest.folder, work_id, work_meta, quality=quality, require_quality=require_quality,
                manifest=manifest,
            )
        except (UserError, OSError, ValueError):
            continue
        if checked["ready"]:
            return checked
        if checked["reason"] and not result["reason"]:
            result = checked
    return result


def inspect_existing_video(radar_folder, work_id, work_meta, *, quality="standard", require_quality=False,
                           manifest=None):
    """只按作品 ID 和清单里已分配给它的专属目录找视频；只下载模式同时核对清晰度。"""
    folder_path = Path(radar_folder).expanduser().resolve()
    wid = str(work_id)
    if manifest is None:
        if not Manifest.exists(folder_path):
            return {"ready": False, "mp4": None, "reason": "", "width_height": ""}
        manifest = Manifest.load(folder_path)
    work = manifest.works.get(wid)
    if not work:
        return {"ready": False, "mp4": None, "reason": "", "width_height": ""}
    candidate = download._existing_file(manifest, work, [])
    if candidate is None or not candidate.is_file():
        return {"ready": False, "mp4": None, "reason": "", "width_height": ""}

    candidate = storage.ensure_inside_material_root(folder_path, candidate)
    probe_res = media.verify_download(candidate, (work_meta or {}).get("时长秒") or 0)
    actual = probe_res.get("宽高") or ""
    if not (probe_res.get("已检查") and probe_res.get("通过")):
        return {
            "ready": False,
            "mp4": None,
            "reason": scrub(probe_res.get("说明") or probe_res.get("原因") or "已有视频验收未通过"),
            "width_height": actual,
        }
    if require_quality:
        actual_h = download._height(actual)
        recorded_q = (work.get("下载") or {}).get("清晰度") or ""
        if quality == "standard" and actual_h and actual_h < 720:
            return {"ready": False, "mp4": None, "reason": f"已有画质 {actual} 低于标准画质", "width_height": actual}
        if quality == "original" and recorded_q != "原画" and actual_h and actual_h < 1080:
            return {"ready": False, "mp4": None, "reason": f"已有画质 {actual} 低于原画", "width_height": actual}
    return {
        "ready": True,
        "mp4": candidate.resolve(),
        "reason": "",
        "width_height": actual,
    }


def capture_video_frame(mp4, expected_seconds=0, *, ffmpeg=None):
    """在视频自己的文件夹里截取三分之一处的一帧；截图失败不影响已下载视频。"""
    video = Path(mp4).expanduser().resolve()
    target = video.parent / FRAME_FILENAME
    if target.is_symlink():
        raise UserError("视频画面路径异常。")
    if target.is_file():
        return target
    tool = Path(ffmpeg).expanduser().resolve() if ffmpeg else paths.require_tool("ffmpeg")
    try:
        seconds = float(expected_seconds or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds <= 0:
        seconds = float(media.probe(video).get("时长秒") or 0)
    timestamp = max(0.0, seconds / 3)
    run_command([
        str(tool), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", f"{timestamp:.3f}", "-i", str(video),
        "-frames:v", "1", "-vf", "scale=216:-2", "-q:v", "2", "-update", "1",
        "-y", str(target),
    ], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=True)
    if not target.is_file() or target.stat().st_size == 0:
        raise UserError("视频画面没有生成。")
    return target


def _work_folder(radar_folder, work_id):
    try:
        manifest = Manifest.load(radar_folder)
        sub = (manifest.works.get(work_id) or {}).get("文件夹") or ""
        return storage.resolve_material_path(radar_folder, sub) if sub else None
    except (UserError, OSError, ValueError):
        return None
def _folder_bytes(folder):
    """算正在下的那条已经落到硬盘上多少字节，用来估下载速度；只看视频和临时文件，不看图片。"""
    if not folder:
        return 0
    total = 0
    try:
        for item in Path(folder).rglob("*"):
            if item.is_file() and not item.is_symlink() and item.suffix.lower() not in (".jpg", ".jpeg", ".json", ".txt"):
                total += item.stat().st_size
    except OSError:
        return total
    return total
def _task_cover_url(task):
    if not isinstance(task, dict):
        return ""
    content = task.get("content") if isinstance(task.get("content"), dict) else {}
    return str(task.get("cover_url") or task.get("coverUrl") or task.get("cover") or content.get("cover_url") or "")
def wechat_cover_url(url):
    """封面只从微信图片域名读取，拒绝本机地址、其他站点和非标准端口。"""
    try:
        parts = urlsplit(str(url or "").strip())
        host = parts.hostname or ""
        domains = ("qpic.cn", "qlogo.cn", "video.qq.com", "weixin.qq.com", "tc.qq.com")
        if (parts.scheme not in ("http", "https") or parts.netloc.lower() != host
                or not any(host == domain or host.endswith("." + domain) for domain in domains)):
            return ""
        return parts._replace(scheme="https", fragment="").geturl()
    except ValueError:
        return ""


class _CoverRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = wechat_cover_url(newurl)
        if not target:
            raise ValueError("无效的封面来源")
        return super().redirect_request(req, fp, code, msg, headers, target)


def save_cover_image(video_dir, url, *, timeout=8, opener=None):
    """把封面图存成视频文件夹里的「封面.jpg」。只存图片本身，不存封面地址；拿不到就算了，不影响下载。"""
    folder = Path(video_dir).expanduser().resolve()
    target = folder / COVER_FILENAME
    if target.is_symlink():
        raise UserError("封面路径异常。")
    if target.is_file() and target.stat().st_size > 0:
        return target
    text = wechat_cover_url(url)
    if not text:
        return None
    # 不走系统上网设置：下载时系统上网设置指向下载器，直接连更稳。
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _CoverRedirect())
    request = urllib.request.Request(text, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(request, timeout=timeout) as response:
        if not str(response.headers.get("Content-Type") or "").lower().startswith("image/"):
            return None
        data = response.read(COVER_MAX_BYTES + 1)
    if not data or len(data) > COVER_MAX_BYTES:
        return None
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return target
def effective_draft_lang(draft_lang, lang_label):
    """按识别语种收窄成品稿语言：粤语、可能是粤语或混合时照用户的选择，其余只出普通话稿。"""
    if draft_lang not in ("mandarin", "cantonese", "both"):
        return draft_lang
    if str(lang_label or "").strip() in ("粤语", "可能是粤语", "混合"):
        return draft_lang
    return "mandarin"


def inspect_existing_transcript(mp4):
    """检查视频是否已有原始识别稿与识别信息。"""
    mp4_path = Path(mp4)
    raw_txt = find_output(mp4_path, RAW_TXT)
    raw_info = find_output(mp4_path, RAW_INFO)
    if not (raw_txt and raw_info):
        return None
    lang_label = ""
    try:
        info = json.loads(raw_info.read_text(encoding="utf-8"))
        lang_label = str(info.get("确认语言") or info.get("初步判断") or "")
    except (OSError, ValueError):
        lang_label = ""
    return {"raw_txt": raw_txt.resolve(), "raw_info": raw_info.resolve(), "lang": lang_label}


def asr_tools_status():
    """检查转文字所需的 FFmpeg 与 SenseVoice 是否齐备。"""
    missing = []
    ffmpeg_path, _ = paths.find_tool("ffmpeg")
    if not ffmpeg_path or not ffmpeg_path.is_file():
        missing.append("FFmpeg（提取音频）")
    sv = paths.find_sensevoice()
    if not sv:
        missing.append("SenseVoice 语音识别模型与运行组件")
    return {"ready": not missing, "missing": missing, "ffmpeg": ffmpeg_path, "sensevoice": sv}


def open_material_file(material_root, rel_path, *, reveal=False, opener=None):
    """安全打开素材目录内的文件或文件夹；越界路径直接拒绝。"""
    target = storage.resolve_material_path(material_root, rel_path, forbid_symlink=True)
    if not target.exists():
        raise FileNotFoundError("找不到要打开的文件或文件夹。")
    if opener is not None:
        opener(target, reveal=reveal)
        return {"opened": True, "path": storage.to_material_rel(material_root, target)}

    if sys.platform == "darwin":
        cmd = ["/usr/bin/open", "-R", str(target)] if (reveal and target.is_file()) else ["/usr/bin/open", str(target)]
        subprocess.run(cmd, check=True, timeout=10)
    elif sys.platform == "win32":
        if reveal and target.is_file():
            run_command(["explorer", f"/select,{target}"], check=False, timeout=10)
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    else:
        open_target = target.parent if (reveal and target.is_file()) else target
        subprocess.run(["xdg-open", str(open_target)], check=True, timeout=10)
    return {"opened": True, "path": storage.to_material_rel(material_root, target)}


def read_material_file(material_root, rel_path, *, max_bytes=2 * 1024 * 1024):
    """安全读取素材目录内的文稿文本文件；越界路径或非文本文件直接拒绝。"""
    target = storage.resolve_material_path(material_root, rel_path, forbid_symlink=True)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("找不到要读取的文稿文件。")
    if target.suffix.lower() not in {".txt", ".md", ".srt"}:
        raise UserError("仅支持在网页内读取文稿文本文件（.txt / .md / .srt）。")
    size = target.stat().st_size
    if size > max_bytes:
        raise UserError("文稿文件过大，请使用电脑软件打开查看。")
    content = target.read_text(encoding="utf-8", errors="replace")
    return {
        "ok": True,
        "path": storage.to_material_rel(material_root, target),
        "content": content,
    }


class _DownloadAdmissionClosed(Exception):
    """这条还没开下，或者整批因共用工具或磁盘出错停止。"""


class BatchTaskJob:
    """滚动提交下载，独立验收文件，最后在本机转写。"""

    def __init__(
        self,
        owner,
        *,
        material_root,
        radar_folder,
        rel_folder,
        task_store,
        work_items,
        mode="script",
        quality="standard",
        draft_lang="mandarin",
        needs_wechat_restart=False,
        pause_seconds=DOWNLOAD_LOOKUP_INTERVAL,
        download_concurrency=DEFAULT_DOWNLOAD_CONCURRENCY,
        poll_interval=0.35,
        sleep_jump_seconds=SLEEP_JUMP_SECONDS,
        on_connected=None,
        on_recovery_status=None,
        on_download_complete=None,
        api_factory=None,
        force_repolish=False,
        asset_base_url="",
        deepseek_model=polish.DEFAULT_MODEL,
        deepseek_base_url=polish.DEFAULT_BASE_URL,
        deepseek_key_fetcher=None,
        deepseek_requester=None,
        session_pid=None,
        cancel_to_paused=False,
        page_lease_seconds=None,
        memory_entries=None,
    ):
        self.id = secrets.token_urlsafe(24)
        self._memory_entries = dict(memory_entries or {})
        self.owner = owner
        self.material_root = Path(material_root).expanduser().resolve()
        self.radar_folder = Path(radar_folder).expanduser().resolve()
        self.rel_folder = str(rel_folder)
        self.task_store = task_store
        self.mode = mode
        self.quality = "standard" if mode == "script" else quality
        self.draft_lang = draft_lang if mode == "script" else "none"
        self.needs_wechat_restart = bool(needs_wechat_restart)
        self.lookup_interval = max(0.0, float(pause_seconds))
        self.download_concurrency = max(1, min(MAX_DOWNLOAD_CONCURRENCY, int(download_concurrency)))
        self._lookup_lock = threading.Lock()
        self._next_lookup = 0.0
        self._admission_lock = threading.Lock()
        self._stopped_items = set()
        self._download_abort = threading.Event()
        self.poll_interval = float(poll_interval)
        self.sleep_jump_seconds = float(sleep_jump_seconds)
        self.on_connected = on_connected
        self.on_recovery_status = on_recovery_status
        self.on_download_complete = on_download_complete
        self.api_factory = api_factory or (lambda: Api(timeout=20))
        self.force_repolish = bool(force_repolish)
        self.asset_base_url = str(asset_base_url or "")
        self.deepseek_model = str(deepseek_model or polish.DEFAULT_MODEL)
        self.deepseek_base_url = str(deepseek_base_url or polish.DEFAULT_BASE_URL)
        self.deepseek_key_fetcher = deepseek_key_fetcher
        self.deepseek_requester = deepseek_requester
        self.session_pid = int(session_pid) if session_pid is not None else None
        self.reuse_session = self.session_pid is not None
        self.session_finished = False
        self.cancel_to_paused = bool(cancel_to_paused)
        self._page_lease_seconds = page_lease_seconds
        self._page_lease = time.monotonic() + page_lease_seconds if page_lease_seconds else None

        self.cancelled = threading.Event()
        self.pause_requested = threading.Event()
        self.done = threading.Event()
        self._lock = threading.Lock()
        self.phase = "queued"
        self.stage = "准备处理"
        self.downloader_pid = None
        self.network_changed = False
        self.recovery_failed = False
        self.recovery_manual = ""
        self.recovery = ""
        self.error = ""
        self._sleep_anchor = None
        self._active_local_id = ""
        self.items = {}
        self.ordered_ids = []

        for item in work_items:
            work_id = str(item["work_id"])
            wid = work_id
            suffix = 2
            while wid in self.items:
                wid = f"{work_id}#{suffix}"
                suffix += 1
            self.ordered_ids.append(wid)
            meta = dict(item.get("work_meta") or {})
            item_radar_folder = Path(item.get("radar_folder") or self.radar_folder).expanduser().resolve()
            item_rel_folder = str(item.get("rel_folder") or storage.to_material_rel(self.material_root, item_radar_folder))
            item_mode = str(item.get("mode") or self.mode)
            item_quality = "standard" if item_mode == "script" else str(item.get("quality") or self.quality)
            item_draft_lang = str(item.get("draft_lang") or (self.draft_lang if item_mode == "script" else "none"))
            sub = radar.radar_folder_name(meta) if meta.get("发布日期") else ""
            existing_mp4 = item.get("existing_mp4")
            self.items[wid] = {
                "task_key": storage.make_task_key(item_rel_folder, work_id),
                "work_id": work_id,
                "work_meta": meta,
                "radar_folder": item_radar_folder,
                "rel_folder": item_rel_folder,
                "mode": item_mode,
                "quality": item_quality,
                "draft_lang": item_draft_lang,
                "sub_folder": sub,
                "needs_download": bool(item.get("needs_download", existing_mp4 is None)),
                "retry_mode": bool(item.get("retry_mode", False)),
                "mp4": Path(existing_mp4) if existing_mp4 else None,
                "raw_txt": None,
                "step": "queued",
                "progress": 100 if existing_mp4 else 0,
                "failed_step": "",
                "error_code": "",
                "error": "",
                "note": "",
                "lang": "",
                "updated_at": now().isoformat(),
                "files": (
                    {"视频": storage.to_material_rel(self.material_root, existing_mp4)}
                    if existing_mp4 else {}
                ),
            }
            if existing_mp4:
                for label, name in (("视频画面", FRAME_FILENAME), ("封面", COVER_FILENAME)):
                    image = Path(existing_mp4).parent / name
                    if image.is_file() and not image.is_symlink():
                        self.items[wid]["files"][label] = storage.to_material_rel(self.material_root, image)
            self._persist_item(wid)

    def _persist_item(self, wid):
        st = self.items[wid]
        meta = st["work_meta"]
        patch = {
            "作品子文件夹": st["sub_folder"],
            "博主": str(meta.get("博主") or ""),
            "封面标题": work_title(meta, st["work_id"]),
            "发布日期": str(meta.get("发布日期") or ""),
            "模式": st["mode"],
            "画质": st["quality"],
            "成品稿语言": st["draft_lang"],
            "步骤": st["step"],
            "失败步骤": st["failed_step"],
            "错误码": st["error_code"],
            "失败原因": st["error"],
            "说明": st.get("note") or "",
            "识别语种": st["lang"],
        }
        if st["files"]:
            patch["结果文件"] = dict(st["files"])
        if st["mp4"] is not None:
            video = Path(st["mp4"])
            patch["复用素材目录"] = (
                storage.to_material_rel(self.material_root, video.parent)
                if not video.is_relative_to(st["radar_folder"]) else ""
            )
        self.task_store.upsert(st["work_id"], patch, radar_folder=st["rel_folder"])

    def _video_result_files(self, wid, mp4, cover_url=""):
        files = {"视频": storage.to_material_rel(self.material_root, mp4)}
        try:
            frame = capture_video_frame(mp4, self.items[wid]["work_meta"].get("时长秒") or 0)
            files["视频画面"] = storage.to_material_rel(self.material_root, frame)
        except (UserError, OSError, ValueError, subprocess.SubprocessError) as err:
            if download_failure(getattr(err, "stderr", None) or err)[0] == "disk_full":
                raise
        try:
            cover = save_cover_image(Path(mp4).parent, cover_url or self.items[wid]["work_meta"].get("_coverUrl") or "")
            if cover:
                files["封面"] = storage.to_material_rel(self.material_root, cover)
        except (UserError, OSError, ValueError) as err:
            if download_failure(err)[0] == "disk_full":
                raise
        return files

    def _update_item(self, wid, **fields):
        with self._lock:
            st = self.items[wid]
            for key, value in fields.items():
                if key == "files":
                    if isinstance(value, dict) and value:
                        merged = dict(st.get("files") or {})
                        merged.update(value)
                        st["files"] = merged
                else:
                    st[key] = value
            st["updated_at"] = now().isoformat()
        self._persist_item(wid)

    def snapshot(self):
        with self._lock:
            items_out = []
            for wid in self.ordered_ids:
                st = self.items[wid]
                items_out.append({
                    "taskKey": st["task_key"],
                    "workId": st["work_id"],
                    "radarFolder": st["rel_folder"],
                    "title": work_title(st["work_meta"], st["work_id"]),
                    "blogger": st["work_meta"].get("博主") or "",
                    "date": st["work_meta"].get("发布日期") or "",
                    "mode": st["mode"],
                    "quality": st["quality"],
                    "draftLang": st["draft_lang"],
                    "step": st["step"],
                    "waiting": st["step"] in ("transcribing", "polishing") and wid != self._active_local_id,
                    "progress": st["progress"],
                    "speedBps": int(st.get("speed_bps") or 0) if st["step"] == "downloading" else 0,
                    "downloadSeconds": st.get("download_seconds", 0),
                    "failedStep": st["failed_step"],
                    "errorCode": st["error_code"],
                    "error": st["error"],
                    "note": st.get("note") or "",
                    "lang": st["lang"],
                    "updatedAt": st["updated_at"],
                    "files": dict(st["files"]),
                })
            return {
                "id": self.id,
                "done": self.done.is_set(),
                "phase": self.phase,
                "stage": self.stage,
                "radarFolder": self.rel_folder,
                "networkChanged": self.network_changed,
                "downloadConcurrency": self.download_concurrency,
                "recoveryFailed": self.recovery_failed,
                "recoveryManual": self.recovery_manual,
                "recovery": self.recovery,
                "error": self.error,
                "items": items_out,
            }

    def renew_page_lease(self):
        if self._page_lease is not None:
            with self._lock:
                self._page_lease = time.monotonic() + self._page_lease_seconds

    def _checkpoint_download(self, delay=0.0):
        if self.cancelled.wait(delay):
            raise UserError("任务已取消")
        if self._sleep_anchor is not None and sleep_detected(self._sleep_anchor, self.sleep_jump_seconds):
            raise UserError("检测到电脑曾休眠，已中断下载，正在恢复上网设置。")
        if self._page_lease is not None and time.monotonic() >= self._page_lease:
            raise UserError(DOWNLOAD_PAGE_TIMEOUT)
        if self.downloader_pid and not service.pid_alive(self.downloader_pid):
            raise UserError("下载器意外退出，正在恢复上网设置。")

    def _wait_for_wechat(self, api, launch):
        with self._lock:
            self.phase = "waiting_wechat"
            self.stage = "等待微信视频号连接"
        started = time.monotonic()
        limit = FIRST_WECHAT_WAIT_SECONDS if self.needs_wechat_restart else REPEAT_WECHAT_WAIT_SECONDS
        while True:
            self._checkpoint_download()
            if self.pause_requested.is_set():
                raise _DownloadAdmissionClosed()
            if time.monotonic() - started >= limit:
                raise UserError("等待连接微信视频号超时，请在微信里打开「视频号」并随便点开一条视频再试。")
            if not service.pid_alive(launch["pid"]):
                raise UserError("下载器意外退出，正在恢复上网设置。")
            if api.channels_connected():
                if self.on_connected:
                    self.on_connected()
                return
            self._checkpoint_download(min(0.4, max(0.05, self.poll_interval)))

    def cancel_queued(self, task_key):
        with self._admission_lock:
            for wid in self.ordered_ids:
                st = self.items[wid]
                if st["task_key"] == task_key and st["step"] == "queued" and wid not in self._stopped_items:
                    self._stopped_items.add(wid)
                    self._update_item(wid, step="interrupted", failed_step="queued",
                                      error_code="interrupted", error="已取消，点「继续」接着下")
                    return True
        return False

    def _check_transfer(self):
        if self._download_abort.is_set():
            raise _DownloadAdmissionClosed()
        self._checkpoint_download()

    def _before_start(self):
        self._check_transfer()
        if self.pause_requested.is_set():
            raise _DownloadAdmissionClosed()

    def _before_lookup(self):
        with self._lookup_lock:
            self._before_start()
            delay = max(0.0, self._next_lookup - time.monotonic())
            self._checkpoint_download(delay)
            self._before_start()
            self._next_lookup = time.monotonic() + self.lookup_interval

    def _download_single(self, api, wid):
        st = self.items[wid]
        radar_folder = st["radar_folder"]
        quality = st["quality"]
        work_id = st["work_id"]
        started_at = None
        used_memory_entry = False
        refreshed_expired_address = False

        def before_start():
            nonlocal started_at
            self._before_start()
            started_at = time.monotonic()

        with self._admission_lock:
            self._before_start()
            if wid in self._stopped_items:
                return
            self._update_item(wid, step="downloading", progress=0, failed_step="", error_code="", error="")
        options = {"before_fetch": self._before_lookup, "before_start": before_start}
        with self._lock:
            self.phase = "downloading"
            self.stage = f"正在下载：{st['work_meta'].get('封面标题') or wid}"

        if st["retry_mode"] or (
            Manifest.exists(radar_folder)
            and (Manifest.load(radar_folder).works.get(work_id, {}).get("下载") or {}).get("状态") in ("失败", "验收失败")
        ):
            retry_order = () if str(st["work_meta"].get("分享短链") or "").strip() else None
            res = radar.download_retry_by_ids(
                radar_folder, [work_id], quality=quality, api=api, order=retry_order, **options,
            )
            if res.get("拿不到新地址"):
                raise UserError(res["拿不到新地址"][0].get("原因") or "拿不到视频新地址")
            if res.get("重试失败"):
                raise UserError(res["重试失败"][0].get("原因") or "创建重试任务失败")
            task_id = (res.get("任务映射") or {}).get(work_id)
        else:
            # 走到这里表示本机没有可复用的合格文件。旧下载器记录可能仍在，需要创建本次真正的任务。
            res = radar.download_start(radar_folder, ids=work_id, quality=quality, api=api,
                                       existing_action="duplicate", memory_entries=self._memory_entries, **options)
            if res.get("创建失败"):
                raise UserError(res["创建失败"][0].get("原因") or "创建下载任务失败")
            if res.get("启动失败"):
                raise UserError(res["启动失败"][0].get("原因") or "启动下载任务失败")
            detail = next(
                (row for row in res.get("明细") or [] if str(row.get("作品ID")) == work_id),
                {},
            )
            used_memory_entry = bool(res.get("要下载")) and detail.get("获取方式") == "memory_parse_sph"
            if res.get("要下载", 0) == 0:
                detail = (res.get("明细") or [{}])[0]
                if str(detail.get("处理") or "").startswith("已有，"):
                    mp4 = storage.resolve_material_path(radar_folder, detail["已有文件"])
                    return mp4, "", 0
                retry_res = radar.download_retry_by_ids(radar_folder, [work_id], quality=quality, api=api, **options)
                if retry_res.get("拿不到新地址"):
                    raise UserError(retry_res["拿不到新地址"][0].get("原因") or "拿不到视频新地址")
                if retry_res.get("重试失败"):
                    raise UserError(retry_res["重试失败"][0].get("原因") or "创建重试任务失败")
            manifest = Manifest.load(radar_folder)
            task_id = (manifest.works.get(work_id, {}).get("下载") or {}).get("任务ID")

        if task_id is None:
            raise UserError("下载器没有创建这条任务，请重试。")
        deadline = time.monotonic() + SINGLE_DOWNLOAD_TIMEOUT_SECONDS
        last_task = {}
        work_dir = _work_folder(radar_folder, work_id)
        speed_mark = (time.monotonic(), _folder_bytes(work_dir))
        while True:
            self._check_transfer()
            stamp, size_now = time.monotonic(), _folder_bytes(work_dir)
            if stamp - speed_mark[0] >= 0.8:
                rate = max(0.0, (size_now - speed_mark[1]) / (stamp - speed_mark[0]))
                with self._lock:
                    old_rate = float(self.items[wid].get("speed_bps") or 0)
                    self.items[wid]["speed_bps"] = int(rate if not old_rate else old_rate * 0.5 + rate * 0.5)
                speed_mark = (stamp, size_now)
            if time.monotonic() > deadline:
                raise UserError("下载等待超时，已中断本批，请点「继续」。")
            matched = next((task for task in api.list_tasks() if str(task.get("id")) == str(task_id)), None)
            if matched is None:
                raise UserError("下载器里找不到这条任务，请重试。")
            last_task = matched
            code = task_status_code(matched)
            pct = matched.get("progress")
            if isinstance(pct, (int, float)):
                with self._lock:
                    self.items[wid]["progress"] = max(0, min(99, int(pct)))
            if code == TASK_DONE:
                break
            if code in TASK_FAILED:
                reason = matched.get("error") or matched.get("error_message") or task_status_text(matched)
                if used_memory_entry and not refreshed_expired_address and _download_address_expired(reason):
                    refreshed_expired_address = True
                    self._memory_entries.pop(work_id, None)
                    with self._lock:
                        self.stage = "下载地址已失效，正在按原分享链接刷新"
                    retry_res = radar.download_retry_by_ids(
                        radar_folder, [work_id], quality=quality, api=api, order=(), **options,
                    )
                    if retry_res.get("拿不到新地址"):
                        raise UserError(retry_res["拿不到新地址"][0].get("原因") or "拿不到视频新地址")
                    if retry_res.get("重试失败"):
                        raise UserError(retry_res["重试失败"][0].get("原因") or "创建重试任务失败")
                    task_id = (retry_res.get("任务映射") or {}).get(work_id)
                    if task_id is None:
                        raise UserError("下载器没有创建这条刷新任务，请重试。")
                    deadline = time.monotonic() + SINGLE_DOWNLOAD_TIMEOUT_SECONDS
                    last_task = {}
                    continue
                raise UserError(scrub(reason))
            if code == TASK_PAUSED:
                raise UserError("下载任务已暂停，请重试。")
            self._checkpoint_download(self.poll_interval)

        elapsed = max(0.1, time.monotonic() - started_at) if started_at is not None else 0
        return last_task, _task_cover_url(last_task), elapsed

    def _finish_download(self, wid, result):
        candidate, cover_url, elapsed = result
        st = self.items[wid]
        folder = st["radar_folder"]
        work_id = st["work_id"]
        if isinstance(candidate, Path):
            mp4 = candidate
        else:
            manifest = Manifest.load(folder)
            work = manifest.works[work_id]
            mp4 = next((Path(path) for path in task_files(candidate)
                        if Path(path).suffix.lower() == ".mp4" and Path(path).is_file()), None)
            if mp4 is None:
                mp4 = download._existing_file(manifest, work, [])
            if mp4 is None:
                raise UserError("任务显示完成，但找不到视频文件。")
            mp4 = storage.ensure_inside_material_root(folder, mp4)
            accepted = dict(work.get("下载") or {})
            # 检查视频时不占用清单的写入锁，让下一条能同时登记和启动。
            download._accept(manifest, work, accepted, mp4)
            with editing(folder) as current:
                current.works[work_id]["下载"] = accepted
            if accepted["状态"] != "已完成":
                raise UserError(scrub(accepted.get("验收") or "视频下载或验收未通过"))
        next_step = "transcribing" if st["mode"] == "script" else "done"
        if elapsed and self.on_download_complete:
            self.on_download_complete(elapsed)
        try:
            files = ({"视频": storage.to_material_rel(self.material_root, mp4)} if self.cancelled.is_set()
                     else self._video_result_files(wid, mp4, cover_url))
        except (UserError, OSError, subprocess.SubprocessError):
            self._update_item(wid, mp4=mp4, progress=100, files={"视频": storage.to_material_rel(self.material_root, mp4)})
            raise
        self._update_item(wid, mp4=mp4, progress=100, step=next_step, download_seconds=elapsed, files=files)
        return mp4

    def _pause_remaining(self, ids, message):
        for wid in ids:
            step = self.items[wid]["step"]
            if step in ("queued", "downloading", "checking", "transcribing", "polishing"):
                self._update_item(
                    wid, step="paused", failed_step=step if step in ("transcribing", "polishing") else "",
                    error_code="batch_paused",
                    error="视频已下完，转文字已暂停。点「全部开始」继续。" if step == "transcribing" else message,
                )
        with self._lock:
            self.stage = "已暂停，点「全部开始」继续"
            self.error = message

    def _run_rolling_downloads(self, api, download_ids, restore_connection):
        pending = list(download_ids)
        transfers = {}
        checks = {}
        reusable = {}
        pending_error = None
        pause_reason = ""

        with ThreadPoolExecutor(self.download_concurrency, thread_name_prefix="video-download") as downloading, \
                ThreadPoolExecutor(self.download_concurrency, thread_name_prefix="video-check") as checking:
            while pending or transfers or checks:
                for future, wid in list({**transfers, **checks}.items()):
                    if not future.done():
                        continue
                    is_transfer = future in transfers
                    (transfers if is_transfer else checks).pop(future)
                    try:
                        result = future.result()
                    except _DownloadAdmissionClosed:
                        continue
                    except (UserError, OSError, subprocess.SubprocessError) as err:
                        if any(hint in str(err) for hint in (
                            "任务已取消", "意外退出", "休眠", "下载等待超时", DOWNLOAD_PAGE_TIMEOUT,
                        )):
                            pending_error = err
                            self._download_abort.set()
                            continue
                        error_code, friendly, stop_batch = download_failure(getattr(err, "stderr", None) or err)
                        if stop_batch:
                            pause_reason = pause_reason or friendly
                            self._download_abort.set()
                        self._update_item(wid, step="failed", failed_step="downloading",
                                          error_code=error_code, error=friendly)
                    except Exception as err:
                        pending_error = err
                        self._download_abort.set()
                    else:
                        if is_transfer and result is not None:
                            self._update_item(wid, step="checking", progress=99, speed_bps=0)
                            checks[checking.submit(self._finish_download, wid, result)] = wid
                        elif not is_transfer and result is not None:
                            reusable[self.items[wid]["work_id"]] = result

                if self.cancelled.is_set() or self.pause_requested.is_set() or self._download_abort.is_set():
                    pending.clear()
                busy_works = {self.items[wid]["work_id"] for wid in (*transfers.values(), *checks.values())}
                while len(transfers) < self.download_concurrency and pending:
                    wid = next((key for key in pending if self.items[key]["work_id"] not in busy_works), None)
                    if wid is None:
                        break
                    pending.remove(wid)
                    work_id = self.items[wid]["work_id"]
                    busy_works.add(work_id)
                    previous = reusable.get(work_id)
                    if previous is not None:
                        with self._admission_lock:
                            if wid not in self._stopped_items:
                                self._update_item(wid, step="checking", progress=99)
                                checks[checking.submit(self._finish_download, wid, (previous, "", 0))] = wid
                    else:
                        transfers[downloading.submit(self._download_single, api, wid)] = wid
                if not pending and not transfers:
                    restore_connection()
                if transfers or checks:
                    wait((*transfers, *checks), return_when=FIRST_COMPLETED)

        if pending_error is not None:
            raise pending_error
        if self.cancelled.is_set():
            raise UserError("任务已取消")
        if pause_reason or self.pause_requested.is_set():
            self._pause_remaining(self.ordered_ids, pause_reason or "已暂停。点「全部开始」继续。")

    def _run_download_phase(self, download_ids):
        with service.runtime_lock(wait=self.reuse_session):
            if not self.reuse_session and (service.port_open(service.API_PORT) or service.port_open(service.PROXY_PORT)):
                raise UserError("下载器已由其他任务启动。请等它结束后再试。")
            self._sleep_anchor = (time.time(), time.monotonic())
            with self._lock:
                self.phase = "starting"
                self.stage = "准备下载" if self.reuse_session else "启动下载器"
            reused = False
            backup_written = False
            owned_pid = self.session_pid if self.reuse_session else None
            started_by_us = False

            def mark_backup():
                nonlocal backup_written
                backup_written = True
                self.network_changed = True

            restored = False

            def restore_connection():
                nonlocal restored
                if restored:
                    return
                restored = True
                self._sleep_anchor = None
                self.downloader_pid = None
                should_stop = (self.reuse_session and owned_pid is not None) or (
                    not reused and (backup_written or owned_pid is not None or started_by_us)
                )
                if should_stop:
                    self.network_changed = True
                    with self._lock:
                        self.phase = "restoring"
                        self.stage = "恢复并核对上网设置"
                    outcome = service.stop_verified()
                    if outcome["全部正常"]:
                        self.recovery_failed = False
                        self.recovery_manual = ""
                        self.recovery = "已结束连接并核对上网设置。"
                        if self.on_recovery_status:
                            self.on_recovery_status(True, "")
                    else:
                        self.recovery_failed = True
                        self.recovery_manual = str(outcome.get("手动处理") or service.manual_restore_hint())
                        self.recovery = recovery_failure_message(outcome)
                        if self.on_recovery_status:
                            self.on_recovery_status(bool(outcome.get("上网设置已核对")), self.recovery)
                if self.reuse_session:
                    self.session_finished = True

            try:
                self._before_start()
                if self.reuse_session:
                    if not service.pid_alive(self.session_pid):
                        raise UserError("下载器意外退出，正在恢复上网设置。")
                    self.network_changed = True
                    self.downloader_pid = self.session_pid
                    api = self.api_factory()
                else:
                    launch = service.start(
                        owner_pid=os.getpid(),
                        checkpoint=self._checkpoint_download,
                        on_backup=mark_backup,
                    )
                    if launch.get("复用"):
                        reused = True
                        raise UserError("另一个工具刚启动了下载器，请在原工具中结束后再试。")
                    started_by_us = True
                    self.network_changed = True
                    owned_pid = launch.get("pid")
                    self.downloader_pid = owned_pid
                    if not launch.get("下载器意外退出时自动恢复网络"):
                        raise UserError("自动恢复程序没有启动，本次连接已结束。")
                    api = self.api_factory()
                    self._wait_for_wechat(api, launch)

                self._run_rolling_downloads(api, download_ids, restore_connection)
            except _DownloadAdmissionClosed:
                self._pause_remaining(self.ordered_ids, "已暂停。点「全部开始」继续。")
            except StructuredUserError as err:
                payload = err.payload or {}
                if payload.get("恢复状态") == "旧备份恢复未核对":
                    self.recovery_failed = True
                    self.recovery_manual = str(payload.get("手动处理") or service.manual_restore_hint())
                    self.recovery = f"旧备份恢复未核对（上网设置未能核对一致）。{self.recovery_manual}"
                    if self.on_recovery_status:
                        self.on_recovery_status(False, self.recovery)
                raise
            finally:
                restore_connection()

    def _run_transcribe_phase(self):
        ready_ids = [
            wid for wid in self.ordered_ids
            if self.items[wid]["mode"] == "script"
            and self.items[wid]["mp4"] is not None
            and self.items[wid]["step"] not in ("failed", "interrupted", "paused", "skipped")
        ]
        if not ready_ids:
            return
        with self._lock:
            self.phase = "transcribing"
            self.stage = "准备本机转写"

        try:
            ffmpeg = paths.require_tool("ffmpeg")
            engine = transcribe.pick_engine("sensevoice")
        except UserError as err:
            msg = scrub(err)
            for wid in ready_ids:
                existing_tr = inspect_existing_transcript(self.items[wid]["mp4"])
                if existing_tr:
                    rel_txt = storage.to_material_rel(self.material_root, existing_tr["raw_txt"])
                    next_step = "polishing" if self.items[wid]["draft_lang"] in ("mandarin", "cantonese", "both") else "done"
                    self._update_item(
                        wid,
                        raw_txt=existing_tr["raw_txt"],
                        step=next_step,
                        progress=100,
                        lang=existing_tr["lang"],
                        files={"原始识别稿": rel_txt},
                    )
                else:
                    self._update_item(
                        wid,
                        step="failed",
                        failed_step="transcribing",
                        error_code="asr_missing",
                        error=msg,
                    )
            return

        threads, niceness = transcribe._threads("normal")
        for wid in ready_ids:
            if self.cancelled.is_set():
                break
            st = self.items[wid]
            mp4 = st["mp4"]
            existing_tr = inspect_existing_transcript(mp4)
            if existing_tr:
                rel_txt = storage.to_material_rel(self.material_root, existing_tr["raw_txt"])
                next_step = "polishing" if self.items[wid]["draft_lang"] in ("mandarin", "cantonese", "both") else "done"
                self._update_item(
                    wid,
                    raw_txt=existing_tr["raw_txt"],
                    step=next_step,
                    progress=100,
                    lang=existing_tr["lang"],
                    failed_step="",
                    error_code="",
                    error="",
                    files={"原始识别稿": rel_txt},
                )
                continue

            self._update_item(wid, step="transcribing", failed_step="", error_code="", error="")
            with self._lock:
                self._active_local_id = wid
                self.stage = f"正在转文字：{st['work_meta'].get('封面标题') or wid}"
            try:
                info, targets = transcribe.transcribe_one(
                    mp4, ffmpeg, None, None, threads, niceness, "auto", "", engine=engine,
                )
                if Manifest.exists(st["radar_folder"]):
                    with transcribe.editing(st["radar_folder"]) as manifest:
                        m_wid = transcribe._work_for(manifest, mp4) or st["work_id"]
                        if m_wid in manifest.works:
                            tr = manifest.works[m_wid].setdefault("转写", {})
                            tr["状态"] = "已识别"
                            tr["语言"] = info["初步判断"]
                            tr["语言依据"] = info["判断依据"]
                            tr.pop("失败原因", None)
                            manifest.refresh_files()
                rel_txt = storage.to_material_rel(self.material_root, targets[RAW_TXT])
                next_step = "polishing" if self.items[wid]["draft_lang"] in ("mandarin", "cantonese", "both") else "done"
                self._update_item(
                    wid,
                    raw_txt=targets[RAW_TXT],
                    step=next_step,
                    progress=100,
                    lang=str(info.get("初步判断") or ""),
                    files={"原始识别稿": rel_txt},
                )
            except transcribe.NoSpeechError:
                if Manifest.exists(st["radar_folder"]):
                    with transcribe.editing(st["radar_folder"]) as manifest:
                        m_wid = transcribe._work_for(manifest, mp4) or st["work_id"]
                        if m_wid in manifest.works:
                            tr = manifest.works[m_wid].setdefault("转写", {})
                            tr["状态"] = "无语音跳过"
                            tr.pop("失败原因", None)
                            manifest.refresh_files()
                self._update_item(
                    wid,
                    step="skipped",
                    progress=100,
                    failed_step="",
                    error_code="no_speech",
                    error="",
                    note="没有人声，已跳过",
                )
            except (UserError, OSError, ValueError) as err:
                self._update_item(
                    wid,
                    step="failed",
                    failed_step="transcribing",
                    error_code="transcribe_failed",
                    error=scrub(err),
                )

    def _run_polish_phase(self):
        polish_ids = [
            wid for wid in self.ordered_ids
            if self.items[wid]["mode"] == "script"
            and self.items[wid]["draft_lang"] in ("mandarin", "cantonese", "both")
            and self.items[wid].get("raw_txt") is not None
            and self.items[wid]["mp4"] is not None
            and self.items[wid]["step"] not in ("failed", "interrupted", "paused", "skipped")
        ]
        if not polish_ids:
            return
        with self._lock:
            self.phase = "polishing"
            self.stage = "准备整理成品稿"

        fetcher = self.deepseek_key_fetcher or (lambda: polish.check_lan_proxy(self.asset_base_url, ""))
        key_info, key_note = fetcher()
        has_direct = bool(key_info and key_info.get("api_key"))
        has_proxy = bool(key_info and key_info.get("proxy_url") and key_info.get("proxy_token"))
        if not has_direct and not has_proxy:
            fallback_note = key_note or "不在公司网络，先出原始识别稿"
            for wid in polish_ids:
                st = self.items[wid]
                existing_files = {}
                item_lang = effective_draft_lang(st["draft_lang"], st.get("lang"))
                for lang_code in (["mandarin", "cantonese"] if item_lang == "both" else [item_lang]):
                    label, filename, _ = polish.LANG_SPECS[lang_code]
                    cand = polish.find_existing_file(st["mp4"], filename)
                    if cand is not None and cand.is_file():
                        existing_files[label] = storage.to_material_rel(self.material_root, cand)
                self._update_item(
                    wid,
                    step="done",
                    progress=100,
                    failed_step="",
                    error_code="",
                    error="",
                    note=fallback_note,
                    files=existing_files,
                )
            return

        api_key = str(key_info.get("api_key") or "") if has_direct else ""
        proxy_url = str(key_info.get("proxy_url") or "") if (has_proxy and not has_direct) else ""
        proxy_token = str(key_info.get("proxy_token") or "") if (has_proxy and not has_direct) else ""
        model = str(key_info.get("model") or self.deepseek_model or polish.DEFAULT_MODEL)
        base_url = str(key_info.get("base_url") or self.deepseek_base_url or polish.DEFAULT_BASE_URL)
        stop_error = None

        for wid in polish_ids:
            if self.cancelled.is_set():
                break
            st = self.items[wid]
            if stop_error is not None:
                self._update_item(
                    wid,
                    step="failed",
                    failed_step="polishing",
                    error_code=stop_error.error_code,
                    error=str(stop_error),
                )
                continue

            self._update_item(wid, step="polishing", failed_step="", error_code="", error="", note="")
            with self._lock:
                self._active_local_id = wid
                self.stage = f"正在整理成稿：{st['work_meta'].get('封面标题') or wid}"
            try:
                res = polish.polish_work(
                    st["mp4"],
                    st["raw_txt"],
                    work_meta=st["work_meta"],
                    draft_lang=effective_draft_lang(st["draft_lang"], st.get("lang")),
                    api_key=api_key,
                    base_url=base_url,
                    model=model,
                    proxy_url=proxy_url,
                    proxy_token=proxy_token,
                    force_overwrite=self.force_repolish,
                    requester=self.deepseek_requester,
                )
                rel_files = {
                    label: storage.to_material_rel(self.material_root, path)
                    for label, path in (res.get("files") or {}).items()
                }
                note_parts = []
                if res.get("skipped") and not res.get("written"):
                    note_parts.append("已有，跳过")
                elif res.get("skipped"):
                    note_parts.append(f"{'、'.join(res['skipped'])}已有，跳过")
                if res.get("review_path"):
                    note_parts.append("含需人工核对项")
                self._update_item(
                    wid,
                    step="done",
                    progress=100,
                    failed_step="",
                    error_code="",
                    error="",
                    note="；".join(note_parts),
                    files=rel_files,
                )
            except polish.PolishError as err:
                partial_rel = {
                    label: storage.to_material_rel(self.material_root, path)
                    for label, path in (err.partial_files or {}).items()
                }
                self._update_item(
                    wid,
                    step="failed",
                    failed_step="polishing",
                    error_code=err.error_code,
                    error=str(err),
                    files=partial_rel or None,
                )
                if err.stop_batch:
                    stop_error = err
            except Exception as err:
                self._update_item(
                    wid,
                    step="failed",
                    failed_step="polishing",
                    error_code="deepseek_error",
                    error=f"整理成品稿时出现异常（{scrub(err)}），原始识别稿仍可正常打开。",
                )

    def _mark_remaining_interrupted(self, message="已取消，点「继续」接着下", error_code="interrupted"):
        for wid in self.ordered_ids:
            st = self.items[wid]
            if st["step"] in ("queued", "downloading", "checking", "transcribing", "polishing"):
                self._update_item(
                    wid,
                    step="interrupted",
                    failed_step=st["step"],
                    error_code=error_code,
                    error=message,
                )

    def run(self):
        try:
            download_ids = [wid for wid in self.ordered_ids if self.items[wid]["needs_download"]]
            if download_ids or self.reuse_session:
                try:
                    self._run_download_phase(download_ids)
                except UserError as err:
                    msg = scrub(err)
                    if self.recovery_failed:
                        rec_msg = f"上网设置未能核对一致，请先手动恢复后再继续。{self.recovery_manual}"
                        self.error = rec_msg
                        self._mark_remaining_interrupted(rec_msg, error_code="recovery_failed")
                        return
                    if any(hint in msg for hint in ("取消", "退出", "休眠", "下载等待超时", DOWNLOAD_PAGE_TIMEOUT)):
                        final_msg = (
                            "检测到电脑曾休眠，已中断下载并核对恢复上网设置，可点击继续。"
                            if "休眠" in msg
                            else msg
                        )
                        self.error = final_msg
                        if self.cancel_to_paused and self.cancelled.is_set():
                            self._pause_remaining(self.ordered_ids, "已暂停，点「全部开始」继续。")
                        else:
                            self._mark_remaining_interrupted(final_msg)
                        return
                    self.error = msg
                    for wid in download_ids:
                        if self.items[wid]["step"] in ("queued", "downloading"):
                            self._update_item(
                                wid,
                                step="failed",
                                failed_step="downloading",
                                error_code="download_failed",
                                error=msg,
                            )

            if self.recovery_failed:
                msg = f"上网设置未能核对一致，请先手动恢复后再继续。{self.recovery_manual}"
                self.error = msg
                self._mark_remaining_interrupted(msg, error_code="recovery_failed")
                return

            if self.error or self.pause_requested.is_set() or any(
                self.items[wid]["step"] == "paused" for wid in download_ids
            ):
                return

            if self.cancelled.is_set():
                if self.cancel_to_paused:
                    self._pause_remaining(self.ordered_ids, "已暂停，点「全部开始」继续。")
                else:
                    self._mark_remaining_interrupted("已取消，点「继续」接着下")
                return

            for wid in self.ordered_ids:
                st = self.items[wid]
                if st["needs_download"] or st["step"] != "queued" or st["mp4"] is None:
                    continue
                self._finish_download(wid, (st["mp4"], "", 0))

            self._run_transcribe_phase()
            if not self.cancelled.is_set():
                self._run_polish_phase()
            if self.cancelled.is_set():
                if self.cancel_to_paused:
                    self._pause_remaining(self.ordered_ids, "已暂停，点「全部开始」继续。")
                else:
                    self._mark_remaining_interrupted("已取消，点「继续」接着下")
        except Exception as err:
            self.error = f"处理任务时出错（{type(err).__name__}）：{scrub(err)}"
            for wid in self.ordered_ids:
                if self.items[wid]["step"] in ("queued", "downloading", "checking", "transcribing", "polishing"):
                    self._update_item(
                        wid,
                        step="failed",
                        failed_step=self.items[wid]["step"],
                        error_code="unexpected_error",
                        error=self.error,
                    )
        finally:
            with self._lock:
                self.phase = "done"
                self.stage = "处理结束"
            self.done.set()
