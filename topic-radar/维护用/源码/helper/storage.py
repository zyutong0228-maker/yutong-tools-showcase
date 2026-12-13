"""工作台素材目录管理、路径安全校验与本机任务记录持久化。"""

import sys
from pathlib import Path

from settings import COMMON

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

import account_lock  # noqa: E402
from wxc import manifest as wxc_manifest  # noqa: E402
from wxc import radar as wxc_radar  # noqa: E402
from wxc.util import UserError, atomic_write_json, now, read_json, sanitize_contacts, scrub  # noqa: E402

DEFAULT_MATERIAL_DIR_NAME = "视频号选题工作台"
WORKBENCH_META_DIR = ".工作台"
TASKS_FILE = "任务记录.json"
POOL_FILE = "博主池.json"
BLOCKLIST_FILE = "屏蔽名单.json"

ACTIVE_TASK_STATES = frozenset({"queued", "downloading", "checking", "transcribing", "polishing"})
ALLOWED_TASK_FIELDS = frozenset({
    "任务键", "作品ID", "所属雷达文件夹", "作品子文件夹", "复用素材目录",
    "博主", "封面标题", "发布日期", "模式", "画质", "成品稿语言",
    "步骤", "中断前步骤", "失败步骤", "错误码", "失败原因", "说明",
    "结果文件", "识别语种", "创建时间", "更新时间",
})
STRING_TASK_FIELDS = ALLOWED_TASK_FIELDS - {"结果文件"}
ALLOWED_POOL_FIELDS = frozenset({"username", "昵称", "认证", "备注", "加入时间"})
ALLOWED_BLOCKLIST_FIELDS = frozenset({"username", "昵称", "头像", "加入时间"})


def default_material_dir():
    """默认素材目录：「文稿 / 视频号选题工作台」。"""
    return (Path.home() / "Documents" / DEFAULT_MATERIAL_DIR_NAME).resolve()


def _private_config_dirs(forbidden_dirs=()):
    home = Path.home().resolve()
    dirs = [
        (home / ".wxc-workbench").resolve(),
        (home / ".wx-channels").resolve(),
        (home / ".wxc-site").resolve(),
    ]
    for item in (forbidden_dirs or ()):
        if item:
            dirs.append(Path(item).expanduser().resolve())
    return dirs


def ensure_not_private_path(target_path, *, forbidden_dirs=()):
    """拒绝指向或包含助手私有配置目录的路径，防止素材读写触及本机密钥与配对信息。"""
    resolved = Path(target_path).expanduser().resolve()
    for priv in _private_config_dirs(forbidden_dirs):
        if resolved == priv or priv in resolved.parents or resolved in priv.parents:
            raise UserError("不能选择或访问本机私有配置目录。")
    return resolved


def validate_material_dir(raw_path, *, forbidden_dirs=()):
    """校验用户设置的素材目录，拒绝空路径、文件、系统根目录、家目录和私有配置目录。"""
    text = str(raw_path or "").strip()
    if not text:
        raise UserError("请填写有效的素材目录路径。")
    raw_expanded = Path(text).expanduser()
    path = raw_expanded.resolve()
    if path.exists() and not path.is_dir():
        raise UserError("选择的路径是一个文件，请选一个文件夹。")
    home = Path.home().resolve()
    if path == path.parent or path == home:
        raise UserError("请选一个专门的子文件夹作为素材目录，不要直接用系统根目录或用户主目录。")
    ensure_not_private_path(path, forbidden_dirs=forbidden_dirs)
    return path


def ensure_inside_material_root(material_root, target_path, *, forbid_symlink=True):
    """核对 target_path 严格位于 material_root 内部，默认禁止任何中间路径或目标本身为符号链接。"""
    root = Path(material_root).expanduser().resolve()
    candidate = Path(target_path)
    if forbid_symlink:
        check = candidate
        while True:
            if check.is_symlink():
                raise UserError("只允许访问素材目录内的文件。")
            if check == root or check == check.parent:
                break
            check = check.parent
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise UserError("只允许访问素材目录内的文件。")
    return resolved


def resolve_material_path(material_root, rel_path, *, forbid_symlink=True):
    """把相对素材目录的路径安全解析为绝对路径，禁止绝对路径、.. 与符号链接越界。"""
    root = Path(material_root).expanduser().resolve()
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise UserError("文件路径无效。")
    raw = rel_path.strip().replace("\\", "/")
    candidate_rel = Path(raw)
    if candidate_rel.is_absolute() or raw.startswith("/"):
        raise UserError("只允许访问素材目录内的文件。")
    if ".." in candidate_rel.parts:
        raise UserError("只允许访问素材目录内的文件。")
    return ensure_inside_material_root(root, root / candidate_rel, forbid_symlink=forbid_symlink)


def to_material_rel(material_root, target_path):
    """把素材目录内的路径转为 POSIX 相对路径；若不在素材目录内则拒绝。"""
    root = Path(material_root).expanduser().resolve()
    resolved = ensure_inside_material_root(root, target_path, forbid_symlink=True)
    return resolved.relative_to(root).as_posix()


def normalize_radar_rel(material_root, radar_folder):
    """把雷达目录（相对或绝对路径）规范为相对素材根目录的 POSIX 路径，并校验证实位于根目录内。"""
    if radar_folder is None:
        return ""
    text = str(radar_folder).strip()
    if not text:
        return ""
    root = Path(material_root).expanduser().resolve()
    raw_path = Path(text)
    if raw_path.is_absolute():
        resolved = ensure_inside_material_root(root, raw_path, forbid_symlink=True)
    else:
        resolved = resolve_material_path(root, text, forbid_symlink=True)
    if resolved == root:
        raise UserError("所属雷达文件夹不能是素材根目录本身。")
    return resolved.relative_to(root).as_posix()


def make_task_key(radar_folder_rel, work_id):
    """按 (所属雷达文件夹, 作品ID) 生成唯一任务键，隔离不同批次的同一条视频。"""
    wid = str(work_id or "").strip()
    if not wid:
        raise UserError("作品 ID 不能为空。")
    rel = str(radar_folder_rel or "").strip().strip("/")
    return f"{rel}::{wid}" if rel else wid


class TaskStore:
    """本机任务记录：<素材目录>/.工作台/任务记录.json，使用跨进程文件锁和原子替换。"""

    def __init__(self, material_root):
        self.material_root = Path(material_root).expanduser().resolve()
        self.meta_dir = self.material_root / WORKBENCH_META_DIR
        self.file_path = self.meta_dir / TASKS_FILE
        self.lock_path = self.meta_dir / (TASKS_FILE + ".lock")

    def _assert_safe_paths(self):
        ensure_inside_material_root(self.material_root, self.meta_dir, forbid_symlink=True)
        ensure_inside_material_root(self.material_root, self.file_path, forbid_symlink=True)
        ensure_inside_material_root(self.material_root, self.lock_path, forbid_symlink=True)

    def _read_unlocked(self):
        self._assert_safe_paths()
        data = read_json(self.file_path, None)
        if not isinstance(data, dict):
            return {"版本": 1, "更新时间": None, "任务": {}}
        data.setdefault("版本", 1)
        data.setdefault("任务", {})
        if not isinstance(data["任务"], dict):
            data["任务"] = {}
        return data

    def _sanitize_entry(self, task_key, work_id, entry):
        raw_entry = dict(entry or {})
        raw_diag = raw_entry.get("诊断")
        raw_radar = raw_entry.get("所属雷达文件夹") or raw_entry.get("雷达文件夹")

        cleaned = {}
        for field in ALLOWED_TASK_FIELDS:
            if field in raw_entry and raw_entry[field] is not None:
                value = raw_entry[field]
                if field in STRING_TASK_FIELDS:
                    if not isinstance(value, str):
                        raise UserError(f"任务字段「{field}」必须是文字。")
                    cleaned[field] = value
                else:
                    if not isinstance(value, dict):
                        raise UserError("结果文件格式无效。")
                    for fk, fv in value.items():
                        if not isinstance(fk, str) or (fv is not None and not isinstance(fv, str)):
                            raise UserError("结果文件格式无效。")
                    cleaned[field] = dict(value)
        cleaned["任务键"] = str(task_key)
        cleaned["作品ID"] = str(work_id)

        if isinstance(raw_diag, dict):
            if not cleaned.get("错误码") and raw_diag.get("错误码") not in (None, ""):
                cleaned["错误码"] = scrub(raw_diag.get("错误码"))[:64]
            if not cleaned.get("失败原因") and raw_diag.get("提示"):
                cleaned["失败原因"] = scrub(raw_diag.get("提示"))

        if raw_radar is not None and not isinstance(raw_radar, str):
            raise UserError("所属雷达文件夹格式无效。")
        rel_radar = normalize_radar_rel(self.material_root, raw_radar)
        if rel_radar:
            cleaned["所属雷达文件夹"] = rel_radar
            radar_abs = ensure_inside_material_root(
                self.material_root, self.material_root / rel_radar, forbid_symlink=True,
            )
        else:
            cleaned.pop("所属雷达文件夹", None)
            radar_abs = None

        for text_key in ("失败原因", "错误码", "说明", "博主", "封面标题", "发布日期", "模式", "画质", "识别语种"):
            if cleaned.get(text_key):
                cleaned[text_key] = sanitize_contacts(scrub(cleaned[text_key]))

        files = cleaned.get("结果文件")
        if isinstance(files, dict):
            reused = cleaned.get("复用素材目录")
            reused_dir = resolve_material_path(self.material_root, reused) if reused else None
            if reused_dir and (not files.get("视频") or resolve_material_path(self.material_root, files["视频"]).parent != reused_dir):
                raise UserError("复用的视频与文件夹不一致。")
            safe_files = {}
            for key, rel in files.items():
                if not rel:
                    continue
                if isinstance(rel, str):
                    target = resolve_material_path(self.material_root, rel, forbid_symlink=True)
                    if radar_abs is not None and not (reused_dir and reused_dir in target.parents):
                        ensure_inside_material_root(radar_abs, target, forbid_symlink=True)
                    safe_files[str(key)] = target.relative_to(self.material_root).as_posix()
            cleaned["结果文件"] = safe_files
        elif files is not None:
            cleaned.pop("结果文件", None)
        return cleaned

    def load_all(self):
        data = self._read_unlocked()
        return dict(data["任务"])

    def get(self, work_id, *, radar_folder=None):
        wid = str(work_id)
        tasks = self._read_unlocked()["任务"]
        if radar_folder is not None:
            rel_radar = normalize_radar_rel(self.material_root, radar_folder)
            return tasks.get(make_task_key(rel_radar, wid))
        direct = tasks.get(wid)
        if direct is not None:
            return direct
        matches = [
            item for item in tasks.values()
            if isinstance(item, dict) and str(item.get("作品ID") or "") == wid
        ]
        return matches[0] if len(matches) == 1 else None

    def find_by_work_id(self, work_id):
        wid = str(work_id)
        tasks = self._read_unlocked()["任务"]
        return [
            dict(item) for item in tasks.values()
            if isinstance(item, dict) and str(item.get("作品ID") or "") == wid
        ]

    def list_tasks(self):
        tasks = [item for item in self._read_unlocked()["任务"].values() if isinstance(item, dict)]
        return sorted(tasks, key=lambda item: str(item.get("更新时间") or ""), reverse=True)

    def upsert(self, work_id, patch, *, radar_folder=None):
        wid = str(work_id)
        patch_dict = dict(patch or {})
        raw_radar = radar_folder if radar_folder is not None else (
            patch_dict.get("所属雷达文件夹") or patch_dict.get("雷达文件夹")
        )
        rel_radar = normalize_radar_rel(self.material_root, raw_radar)
        task_key = make_task_key(rel_radar, wid)

        self._assert_safe_paths()
        with wxc_manifest.file_lock(self.lock_path):
            data = self._read_unlocked()
            current = dict(data["任务"].get(task_key) or {"任务键": task_key, "作品ID": wid})
            if rel_radar:
                current["所属雷达文件夹"] = rel_radar
            for key, value in patch_dict.items():
                if key in ("雷达文件夹", "所属雷达文件夹"):
                    continue
                if key == "诊断":
                    current["诊断"] = value
                    continue
                if key not in ALLOWED_TASK_FIELDS:
                    continue
                if key == "结果文件" and isinstance(value, dict):
                    merged_files = dict(current.get("结果文件") or {})
                    if value.get("视频") and merged_files.get("视频") != value["视频"]:
                        merged_files = {}
                    merged_files.update(value)
                    current["结果文件"] = merged_files
                else:
                    current[key] = value
            current["更新时间"] = now().isoformat()
            data["任务"][task_key] = self._sanitize_entry(task_key, wid, current)
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return dict(data["任务"][task_key])

    def dismiss(self, task_keys, *, allowed_steps=("failed", "interrupted", "paused")):
        """把已经停下的任务记录从队列里移走（只删记录，不动视频和文稿文件）。返回实际移走的条数。"""
        wanted = {str(key) for key in (task_keys or []) if str(key or "").strip()}
        if not wanted:
            return 0
        self._assert_safe_paths()
        if not self.file_path.is_file():
            return 0
        with wxc_manifest.file_lock(self.lock_path):
            data = self._read_unlocked()
            removed = 0
            for key in list(data["任务"].keys()):
                entry = data["任务"][key]
                if key in wanted and isinstance(entry, dict) and str(entry.get("步骤") or "") in allowed_steps:
                    data["任务"].pop(key)
                    removed += 1
            if removed:
                data["更新时间"] = now().isoformat()
                self._assert_safe_paths()
                atomic_write_json(self.file_path, data)
            return removed


class BlocklistStore:
    """关键词搜索屏蔽名单：固定本机工作目录，不随素材保存位置切换。"""

    _legacy_directory = False

    def __init__(self, state_dir):
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.meta_dir = self.state_dir
        self.file_path = self.meta_dir / BLOCKLIST_FILE
        self.lock_path = self.meta_dir / (BLOCKLIST_FILE + ".lock")

    def _assert_safe_paths(self):
        ensure_inside_material_root(self.state_dir, self.meta_dir, forbid_symlink=True)
        ensure_inside_material_root(self.state_dir, self.file_path, forbid_symlink=True)
        ensure_inside_material_root(self.state_dir, self.lock_path, forbid_symlink=True)

    def _read_unlocked(self):
        self._assert_safe_paths()
        data = read_json(self.file_path, None)
        if not isinstance(data, dict):
            return {"版本": 1, "更新时间": None, "账号": {}}
        data.setdefault("版本", 1)
        data.setdefault("账号", {})
        if not isinstance(data["账号"], dict):
            data["账号"] = {}
        return data

    @staticmethod
    def _sanitize_entry(username, entry):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("屏蔽账号标识不能为空。")
        raw = dict(entry or {})
        cleaned = {"username": uname}
        for field in ALLOWED_BLOCKLIST_FIELDS - {"username"}:
            value = raw.get(field, "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise UserError(f"屏蔽名单字段「{field}」必须是文字。")
            cleaned[field] = sanitize_contacts(scrub(value.strip()))
        if not cleaned.get("昵称"):
            cleaned["昵称"] = uname
        if not cleaned.get("加入时间"):
            cleaned["加入时间"] = now().isoformat()
        return cleaned

    @staticmethod
    def _to_public(entry):
        return {
            "username": str(entry.get("username") or ""),
            "nickname": str(entry.get("昵称") or ""),
            "avatar": str(entry.get("头像") or ""),
            "addedAt": str(entry.get("加入时间") or ""),
        }

    def list_accounts(self):
        data = self._read_unlocked()
        rows = [
            self._to_public(item)
            for item in data["账号"].values()
            if isinstance(item, dict) and str(item.get("username") or "").strip()
        ]
        return sorted(rows, key=lambda item: item["addedAt"], reverse=True)

    def usernames(self):
        return {item["username"] for item in self.list_accounts()}

    def add(self, username, nickname, avatar="", added_at=None, exact=False):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("缺少账号唯一编号，无法屏蔽。")
        self._assert_safe_paths()
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            existing = data["账号"].get(uname)
            existing_dict = existing if isinstance(existing, dict) else {}
            entry = {
                "username": uname,
                "昵称": str(nickname if exact else (nickname or existing_dict.get("昵称") or uname)).strip(),
                "头像": str(avatar if exact else (avatar or existing_dict.get("头像") or "")).strip(),
                "加入时间": str(added_at or existing_dict.get("加入时间") or now().isoformat()),
            }
            cleaned = self._sanitize_entry(uname, entry)
            data["账号"][uname] = cleaned
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return self._to_public(cleaned)

    def restore_order(self, usernames):
        """按恢复记录里的展示顺序重建字典，保留相同加入时间条目的稳定排序。"""
        self._assert_safe_paths()
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            entries = data["账号"]
            ordered = list(dict.fromkeys(str(item) for item in (usernames or ()) if str(item) in entries))
            seen = set(ordered)
            ordered.extend(item for item in entries if item not in seen)
            if list(entries) == ordered:
                return
            data["账号"] = {item: entries[item] for item in ordered}
            data["更新时间"] = now().isoformat()
            atomic_write_json(self.file_path, data)

    def remove(self, username):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("缺少要解除屏蔽的账号唯一编号。")
        self._assert_safe_paths()
        if not self.file_path.is_file():
            return False
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            if uname not in data["账号"]:
                return False
            data["账号"].pop(uname, None)
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return True


class PoolStore:
    """对标博主池：<素材目录>/.工作台/博主池.json，绝不保存简介或联系方式。"""

    _legacy_directory = True

    def __init__(self, material_root):
        self.material_root = Path(material_root).expanduser().resolve()
        self.meta_dir = self.material_root / WORKBENCH_META_DIR
        self.file_path = self.meta_dir / POOL_FILE
        self.lock_path = self.meta_dir / (POOL_FILE + ".lock")

    def _assert_safe_paths(self):
        ensure_inside_material_root(self.material_root, self.meta_dir, forbid_symlink=True)
        ensure_inside_material_root(self.material_root, self.file_path, forbid_symlink=True)
        ensure_inside_material_root(self.material_root, self.lock_path, forbid_symlink=True)

    def _read_unlocked(self):
        self._assert_safe_paths()
        data = read_json(self.file_path, None)
        if not isinstance(data, dict):
            return {"版本": 1, "更新时间": None, "博主": {}}
        data.setdefault("版本", 1)
        data.setdefault("博主", {})
        if not isinstance(data["博主"], dict):
            data["博主"] = {}
        return data

    def _sanitize_entry(self, username, entry):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("博主账号标识不能为空。")
        raw = dict(entry or {})
        cleaned = {"username": uname}
        for field in ALLOWED_POOL_FIELDS:
            if field == "username":
                continue
            value = raw.get(field, "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise UserError(f"博主字段「{field}」必须是文字。")
            cleaned[field] = sanitize_contacts(scrub(value.strip()))
        if not cleaned.get("昵称"):
            cleaned["昵称"] = uname
        if not cleaned.get("加入时间"):
            cleaned["加入时间"] = now().isoformat()
        return cleaned

    @staticmethod
    def _to_public(entry):
        return {
            "username": str(entry.get("username") or ""),
            "nickname": str(entry.get("昵称") or ""),
            "auth": str(entry.get("认证") or ""),
            "note": str(entry.get("备注") or ""),
            "addedAt": str(entry.get("加入时间") or ""),
        }

    def list_bloggers(self):
        data = self._read_unlocked()
        rows = [
            self._to_public(item)
            for item in data["博主"].values()
            if isinstance(item, dict) and str(item.get("username") or "").strip()
        ]
        return sorted(rows, key=lambda item: item["addedAt"], reverse=True)

    def add(self, username, nickname, auth="", note=None, added_at=None):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("缺少博主账号标识，无法加入博主池。")
        self._assert_safe_paths()
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            existing = data["博主"].get(uname)
            existing_dict = existing if isinstance(existing, dict) else {}
            entry = {
                "username": uname,
                "昵称": str(nickname or existing_dict.get("昵称") or uname).strip(),
                "认证": str(auth if auth is not None else (existing_dict.get("认证") or "")).strip(),
                "备注": str(existing_dict.get("备注") or "" if note is None else note).strip()[:200],
                "加入时间": str(added_at or existing_dict.get("加入时间") or now().isoformat()),
            }
            cleaned = self._sanitize_entry(uname, entry)
            data["博主"][uname] = cleaned
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return self._to_public(cleaned)

    def restore_order(self, usernames):
        """按恢复记录里的展示顺序重建字典，保留相同加入时间条目的稳定排序。"""
        self._assert_safe_paths()
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            entries = data["博主"]
            ordered = list(dict.fromkeys(str(item) for item in (usernames or ()) if str(item) in entries))
            seen = set(ordered)
            ordered.extend(item for item in entries if item not in seen)
            if list(entries) == ordered:
                return
            data["博主"] = {item: entries[item] for item in ordered}
            data["更新时间"] = now().isoformat()
            atomic_write_json(self.file_path, data)

    def remove(self, username):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("缺少要移出的博主账号标识。")
        self._assert_safe_paths()
        if not self.file_path.is_file():
            return False
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            if uname not in data["博主"]:
                return False
            data["博主"].pop(uname, None)
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return True

    def update_note(self, username, note):
        uname = str(username or "").strip()
        if not uname:
            raise UserError("缺少要修改备注的博主账号标识。")
        self._assert_safe_paths()
        with account_lock.lock(self.lock_path, legacy_directory=self._legacy_directory):
            data = self._read_unlocked()
            existing = data["博主"].get(uname)
            if not isinstance(existing, dict):
                raise UserError("博主池里找不到这位博主。")
            updated = dict(existing)
            updated["备注"] = str(note or "").strip()[:200]
            cleaned = self._sanitize_entry(uname, updated)
            data["博主"][uname] = cleaned
            data["更新时间"] = now().isoformat()
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            self._assert_safe_paths()
            atomic_write_json(self.file_path, data)
            return self._to_public(cleaned)
