"""素材清单：每个博主文件夹一份 `素材清单.json`，以作品 ID 为键。

下载、数据、转写三个技能都读写它，Excel 和完成情况汇报都从它生成。
清单里的文件路径一律相对于博主文件夹，文件夹改名后只需改前缀。
写入时加锁，并先写临时文件再改名，两个技能同时写也不会互相覆盖或写坏。
"""

import contextlib
import os
import time
from pathlib import Path

from .util import UserError, atomic_write_json, now, read_json

MANIFEST_NAME = "素材清单.json"
EXCEL_NAME = "作品数据总表.xlsx"
RADAR_RESULT_NAME = "雷达结果.json"
RADAR_MODE = "选题雷达"
VERSION = 1
REACTION_VERSION_FIELD = "互动口径版本"
REACTION_VERSION = 2

# 每条作品文件夹里的固定文件名
RAW_TXT = "原始识别稿.txt"
RAW_SRT = "原始识别稿.srt"
RAW_INFO = "识别信息.json"
DRAFT_MANDARIN = "脚本文案.txt"
DRAFT_CANTONESE = "粤语逐字稿.txt"
REVIEW_NOTES = "需人工核对.txt"
PROCESS_DIR = "识别过程"
PROCESS_FILES = frozenset({RAW_TXT, RAW_SRT, RAW_INFO, REVIEW_NOTES})


def current_counts(data):
    """读取旧互动数据时按正确口径展示，原文件由确认后的修正命令更新。"""
    data = data or {}
    if REACTION_VERSION_FIELD in data or not ("点赞" in data or "红心" in data):
        return data
    corrected = dict(data, **{REACTION_VERSION_FIELD: REACTION_VERSION})
    for source, target in (("点赞", "红心"), ("红心", "点赞")):
        corrected.pop(target, None)
        if source in data:
            corrected[target] = data[source]
    return corrected


class Manifest:
    def __init__(self, folder, data):
        self.folder = Path(folder).resolve()
        self.data = data

    # ---- 读写 ----

    @staticmethod
    def path_for(folder):
        return Path(folder).resolve() / MANIFEST_NAME

    @classmethod
    def exists(cls, folder):
        path = cls.path_for(folder)
        return not path.is_symlink() and path.is_file()

    @classmethod
    def load(cls, folder, create=False):
        folder = Path(folder).expanduser().resolve()
        path = cls.path_for(folder)
        if path.is_symlink():
            raise UserError("素材清单不能是链接文件。")
        data = read_json(path)
        if data is None:
            if not create:
                raise UserError(f"{folder} 里还没有素材清单。先用数据抓取或下载建立清单")
            data = {"版本": VERSION, "账号": {}, "更新时间": None, "作品": {}, "记录": []}
        data.setdefault("作品", {})
        data.setdefault("记录", [])
        data.setdefault("账号", {})
        return cls(folder, data)

    def save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.data["更新时间"] = now().isoformat()
        self.data["记录"] = self.data["记录"][-100:]
        path = self.path_for(self.folder)
        if path.is_symlink():
            raise UserError("素材清单不能是链接文件。")
        atomic_write_json(path, self.data)

    def log(self, action, detail):
        self.data["记录"].append({"时间": now().isoformat(), "操作": action, "说明": detail})

    # ---- 账号与模式 ----

    @property
    def is_radar(self):
        return self.data.get("模式") == RADAR_MODE

    def bind_radar(self, keywords=None):
        account = self.data.get("账号") or {}
        if account.get("username") and not self.is_radar:
            raise UserError(
                f"这个文件夹已经属于单个博主（{account.get('昵称') or ''} {account.get('username')}），"
                "不能放选题雷达的多博主视频。请换一个文件夹"
            )
        self.data["模式"] = RADAR_MODE
        self.data["账号"] = {"类型": RADAR_MODE}
        if keywords is not None:
            self.data["关键词"] = list(keywords)

    def bind_account(self, username, nickname=""):
        if self.is_radar:
            raise UserError("这个文件夹是选题雷达的多博主专题文件夹，不能绑定单个博主。请换一个博主文件夹")
        account = self.data["账号"]
        old = account.get("username")
        if old and username and old != username:
            raise UserError(
                f"这个文件夹已经属于另一个账号（{account.get('昵称') or ''} {old}），"
                f"不能混放 {nickname or ''} {username}。请换一个文件夹"
            )
        if username:
            account["username"] = username
        if nickname:
            account["昵称"] = nickname

    # ---- 作品 ----

    @property
    def works(self):
        return self.data["作品"]

    def get(self, work_id):
        return self.works.get(str(work_id))

    def upsert(self, info):
        """写入或更新作品的基本信息，不动下载、转写记录。"""
        work_id = str(info["作品ID"])
        work = self.works.setdefault(work_id, {"作品ID": work_id})
        keep_title = work.get("封面标题来源") in ("人工核对", "旧表")
        for key, value in info.items():
            # 人工核对过、或旧版按封面图整理过的标题，不被平台短标题覆盖
            if keep_title and key in ("封面标题", "封面标题来源"):
                continue
            work[key] = value
        return work

    def set_counts(self, work_id, counts, captured_at):
        work = self.works[str(work_id)]
        work["数据"] = dict(counts, 抓取时间=captured_at, **{REACTION_VERSION_FIELD: REACTION_VERSION})

    def assign_folder(self, work_id, desired):
        """给作品分配独立文件夹名。已分配过就沿用；和别的作品重名时加 -2、-3。"""
        work = self.works[str(work_id)]
        if work.get("文件夹"):
            return work["文件夹"]
        taken = {w.get("文件夹") for wid, w in self.works.items() if wid != str(work_id) and w.get("文件夹")}
        name = desired
        index = 2
        while name in taken:
            name = f"{desired}-{index}"
            index += 1
        work["文件夹"] = name
        return name

    def abs(self, relative):
        if not relative:
            return None
        return self.folder / relative

    def rel(self, path):
        path = Path(path).resolve()
        try:
            return path.relative_to(self.folder).as_posix()
        except ValueError:
            return str(path)

    def work_dir(self, work_id):
        work = self.works[str(work_id)]
        if not work.get("文件夹"):
            raise UserError(f"作品 {work_id} 还没有分配文件夹")
        return self.folder / work["文件夹"]

    def sorted_ids(self, by="转发"):
        def metric(key):
            def key_fn(wid):
                value = current_counts(self.works[wid].get("数据")).get(key)
                return -1 if value is None else value

            return key_fn

        def published(wid):
            return self.works[wid].get("发布时间") or ""

        # 先按发布时间新→旧排，再按互动数字高→低稳定排序：数字相同的，新作品在前。
        ids = sorted(self.works, key=published, reverse=True)
        if by in ("转发", "红心", "点赞", "评论"):
            ids = sorted(ids, key=metric(by), reverse=True)
        return ids

    # ---- 从磁盘刷新文件状态 ----

    def refresh_files(self):
        """按实际文件更新每条作品的视频和文稿状态。AI 写完文稿后调用一次即可登记。"""
        for work in self.works.values():
            download = work.setdefault("下载", {})
            mp4 = self.abs(download.get("MP4"))
            if download.get("MP4"):
                download["文件存在"] = bool(mp4 and mp4.is_file())
                if download["文件存在"] and not download.get("实际宽高"):
                    from .media import probe  # 旧素材登记时没查过分辨率，补查一次后记下

                    checked = probe(mp4)
                    if checked.get("宽高"):
                        download["实际宽高"] = checked["宽高"]
                        download.setdefault("时长秒", checked.get("时长秒"))
            transcript = work.setdefault("转写", {})
            if mp4 and mp4.is_file():
                finder = lambda filename, mp4=mp4: find_output(mp4, filename)  # noqa: E731
            elif work.get("文件夹") and (self.folder / work["文件夹"]).is_dir():
                base = self.folder / work["文件夹"]
                finder = lambda filename, base=base: (  # noqa: E731
                    (_nonempty(base / PROCESS_DIR / filename) if filename in PROCESS_FILES else None)
                    or _nonempty(base / filename)
                )
            else:
                continue
            for key, filename in [("原始识别稿", RAW_TXT), ("识别信息", RAW_INFO), ("普通话稿", DRAFT_MANDARIN),
                                  ("粤语逐字稿", DRAFT_CANTONESE), ("人工核对说明", REVIEW_NOTES)]:
                found = finder(filename)
                transcript[key] = self.rel(found) if found else None
            if transcript.get("原始识别稿") and transcript.get("状态") in (None, "未开始"):
                transcript["状态"] = "已识别"
            drafts_done = transcript.get("普通话稿") or transcript.get("粤语逐字稿")
            if drafts_done:
                transcript["文稿状态"] = "需人工核对" if transcript.get("人工核对说明") else "已完成"
            elif transcript.get("原始识别稿"):
                transcript["文稿状态"] = "待整理"
            else:
                transcript["文稿状态"] = "未开始"



# ---------------- 文稿文件命名 ----------------
# 规则：视频所在文件夹里只有这一个 MP4 → 用固定文件名（原始识别稿.txt、脚本文案.txt……）；
# 同一文件夹里有多个 MP4 → 每个文件前面加“视频名-”，互不覆盖（旧版的 bug 就是这里共用了一个文件名）。

def _local_output(path):
    return not path.is_symlink() and not path.parent.is_symlink()


def _nonempty(path):
    return path if _local_output(path) and path.is_file() and path.stat().st_size > 0 else None


def single_video_dir(mp4):
    return len([p for p in Path(mp4).parent.glob("*.mp4") if not p.name.startswith(".")]) <= 1


def fixed_owner(directory):
    """固定文件名那套文稿属于哪个视频：先看 识别过程/识别信息.json，再看老位置同目录 识别信息.json。没有记录返回 None。"""
    base = Path(directory)
    for info in (base / PROCESS_DIR / RAW_INFO, base / RAW_INFO):
        if not _local_output(info) or not info.is_file():
            continue
        try:
            import json

            owner = json.loads(info.read_text(encoding="utf-8")).get("视频") or None
            if owner:
                return owner
        except (ValueError, OSError):
            continue
    return None


def _owns_fixed(mp4):
    """固定文件名的文稿是不是这个视频的。
    有识别信息：看里面记的视频名；没有识别信息（旧素材只有 脚本文案.txt）：只有文件夹里就这一个视频时才算。"""
    owner = fixed_owner(mp4.parent)
    if owner is not None:
        return owner == mp4.name
    return single_video_dir(mp4)


def output_path(mp4, filename):
    """新文稿写到哪。过程文件放进 识别过程/，成品稿放视频目录；一旦定下，加减视频也不变。"""
    mp4 = Path(mp4)
    proc_dir = mp4.parent / PROCESS_DIR
    target_dir = proc_dir if filename in PROCESS_FILES else mp4.parent
    def checked(path):
        if not _local_output(path):
            raise UserError("文稿保存位置不能是链接文件或链接文件夹。")
        return path

    prefixed = target_dir / f"{mp4.stem}-{filename}"
    for base in (proc_dir, mp4.parent):
        if _nonempty(base / f"{mp4.stem}-{RAW_INFO}") or _nonempty(base / f"{mp4.stem}_{RAW_INFO}"):
            return checked(prefixed)
    owner = fixed_owner(mp4.parent)
    if owner == mp4.name:
        return checked(target_dir / filename)
    has_unowned_target = bool(_nonempty(target_dir / filename) or (filename in PROCESS_FILES and _nonempty(mp4.parent / filename)))
    if owner is None and single_video_dir(mp4) and not has_unowned_target:
        return checked(target_dir / filename)
    return checked(prefixed)


def find_output(mp4, filename):
    """找某个视频的文稿。过程文件先找 识别过程/ 再找老位置；兼容：视频名-、视频名_、属于这个视频的固定文件名。"""
    mp4 = Path(mp4)
    dirs = (mp4.parent / PROCESS_DIR, mp4.parent) if filename in PROCESS_FILES else (mp4.parent,)
    owns_fixed = _owns_fixed(mp4)
    for base in dirs:
        for candidate in (base / f"{mp4.stem}-{filename}", base / f"{mp4.stem}_{filename}"):
            if _nonempty(candidate):
                return candidate
        if owns_fixed:
            found = _nonempty(base / filename)
            if found:
                return found
    return None


def find_manifest_for(path, levels=3):
    """从视频或文件夹往上找素材清单所在的博主文件夹。"""
    current = Path(path).resolve()
    if current.is_file():
        current = current.parent
    for _ in range(levels + 1):
        if (current / MANIFEST_NAME).is_file():
            return current
        if current.parent == current:
            break
        current = current.parent
    return None


@contextlib.contextmanager
def file_lock(lock_path, timeout=60, busy_message=None):
    """跨进程文件锁：原子创建锁文件，超过 300 秒视为遗留死锁自动清理。"""
    lock = Path(lock_path).expanduser().resolve()
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout
    while True:
        try:
            handle = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(handle, str(os.getpid()).encode())
            os.close(handle)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 300:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise UserError(
                    busy_message
                    or f"文件正被另一个任务使用（{lock}）。等它结束再试；确认没有任务在跑时可删除这个锁文件"
                )
            time.sleep(0.3)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


@contextlib.contextmanager
def manifest_lock(folder, timeout=60):
    """与素材清单的其他写入操作共用同一把锁。"""
    folder = Path(folder).expanduser().resolve()
    lock = folder / (MANIFEST_NAME + ".lock")
    with file_lock(
        lock,
        timeout=timeout,
        busy_message=f"素材清单正被另一个任务使用（{lock}）。等它结束再试；确认没有任务在跑时可删除这个锁文件",
    ):
        yield


@contextlib.contextmanager
def editing(folder, create=False, timeout=60):
    """加锁读取 → 修改 → 保存。用法：with editing(folder) as manifest: ..."""
    with manifest_lock(folder, timeout=timeout):
        manifest = Manifest.load(folder, create=create)
        yield manifest
        manifest.save()
