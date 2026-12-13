"""团队选题的本机预选、公共存储与局域网请求。"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

from settings import COMMON

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

import account_lock  # noqa: E402
from wxc.util import atomic_write_json, atomic_write_text, read_json, sanitize_contacts, scrub

MAX_VIDEO_BYTES = 1024 * 1024 * 1024
MIN_FREE_BYTES = 10 * 1024 * 1024 * 1024
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MAX_COVER_BYTES = 5 * 1024 * 1024
VIDEO_RETENTION_SECONDS = 28 * 24 * 60 * 60
PASSWORD_ITERATIONS = 200000
PASSWORD_LOCK_SECONDS = 5 * 60
SESSION_FILE = "登录凭证.json"
PASSWORD_FILE = "领导口令.json"
RECORDS_FILE = "提交记录.json"
WORK_FIELDS = frozenset({
    "id", "date", "published", "blogger", "bloggerUsername", "desc", "shortTitle", "title",
    "keywords", "hitCount", "tags", "duration", "coverUrl", "forward", "fav", "like", "comment",
})
WORK_TEXT_FIELDS = frozenset({
    "id", "date", "published", "blogger", "bloggerUsername", "desc", "shortTitle", "title", "coverUrl",
})
WORK_COUNT_FIELDS = frozenset({"forward", "fav", "like", "comment"})
PREPARE_FIELDS = frozenset({"work", "account", "title", "note", "script", "videoSize", "cover"})
SAFE_SPACE_MESSAGE = "公共电脑空间不够，请联系维护的人"


class TeamError(Exception):
    def __init__(self, status, message, code=""):
        super().__init__(message)
        self.status = int(status)
        self.code = str(code or "")


def default_data_dir():
    override = os.environ.get("WXC_TEAM_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".wxc-site" / "team-topics"


def _now_iso(timestamp=None):
    value = time.time() if timestamp is None else float(timestamp)
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def _clean_text(value, limit, *, contacts=True):
    text = str(value or "").strip()
    if contacts:
        text = sanitize_contacts(text)
    return text[:limit]


def clean_profile(name, accounts):
    cleaned_name = _clean_text(name, 20, contacts=False)
    if not cleaned_name:
        raise TeamError(400, "请填写你的名字。")
    if not isinstance(accounts, list):
        raise TeamError(400, "请至少填写一个负责的账号。")
    cleaned_accounts = []
    for value in accounts:
        if not isinstance(value, str):
            raise TeamError(400, "账号名字格式无效。")
        account = _clean_text(value, 20, contacts=False)
        if not account:
            continue
        if account.casefold() in {item.casefold() for item in cleaned_accounts}:
            continue
        cleaned_accounts.append(account)
    if not cleaned_accounts:
        raise TeamError(400, "请至少填写一个负责的账号。")
    if len(cleaned_accounts) > 20:
        raise TeamError(400, "负责的账号最多填 20 个。")
    return cleaned_name, cleaned_accounts


def clean_work(value):
    if not isinstance(value, dict):
        raise TeamError(400, "作品资料格式无效。")
    unknown = set(value) - WORK_FIELDS
    if unknown:
        raise TeamError(400, "作品资料含有不允许保存的字段。")
    work = {}
    for key in WORK_TEXT_FIELDS:
        if key not in value:
            continue
        if not isinstance(value[key], str):
            raise TeamError(400, "作品文字资料格式无效。")
        limit = 4000 if key == "desc" else 512
        work[key] = _clean_text(value[key], limit, contacts=key != "coverUrl")
    work["id"] = str(work.get("id") or "").strip()
    if not work["id"] or len(work["id"]) > 128 or not re.fullmatch(r"[A-Za-z0-9_.:@-]+", work["id"]):
        raise TeamError(400, "作品编号无效。")
    cover = str(work.get("coverUrl") or "").strip()
    if cover:
        try:
            parts = urlsplit(cover)
            host = parts.hostname or ""
            domains = ("qpic.cn", "qlogo.cn", "video.qq.com", "weixin.qq.com", "tc.qq.com")
            if (parts.scheme not in ("http", "https") or parts.username is not None
                    or not any(host == domain or host.endswith("." + domain) for domain in domains)):
                cover = ""
            else:
                cover = parts._replace(scheme="https", fragment="").geturl()
        except ValueError:
            cover = ""
    work["coverUrl"] = cover
    for key in WORK_COUNT_FIELDS:
        raw = value.get(key)
        if raw is None or raw == "":
            work[key] = None
        elif type(raw) is int and 0 <= raw <= 10**12:
            work[key] = raw
        else:
            raise TeamError(400, "作品互动数字格式无效。")
    duration = value.get("duration", 0)
    if type(duration) not in (int, float) or not 0 <= duration <= 86400:
        raise TeamError(400, "作品时长格式无效。")
    work["duration"] = duration
    for key in ("tags", "keywords"):
        raw = value.get(key, [])
        if not isinstance(raw, list) or len(raw) > 50 or not all(isinstance(item, str) for item in raw):
            raise TeamError(400, "作品话题格式无效。")
        work[key] = [_clean_text(item, 100) for item in raw if item.strip()][:50]
    hit_count = value.get("hitCount", len(work["keywords"]))
    if type(hit_count) is not int or not 0 <= hit_count <= 50:
        raise TeamError(400, "作品命中数字格式无效。")
    work["hitCount"] = hit_count
    return work


def _safe_relative_folder(value):
    text = str(value or "").strip().replace("\\", "/")
    path = PurePosixPath(text)
    if not text or text.startswith("/") or path.is_absolute() or ".." in path.parts or len(text) > 512:
        raise TeamError(400, "作品所属文件夹无效。")
    return path.as_posix()


def _decode_cover(value):
    if value in (None, ""):
        return b"", ""
    if not isinstance(value, str) or not value.startswith("data:image/") or ";base64," not in value:
        raise TeamError(400, "封面格式无效。")
    header, encoded = value.split(";base64,", 1)
    if len(encoded) > (MAX_COVER_BYTES * 4 // 3 + 16):
        raise TeamError(413, "封面图片过大。")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise TeamError(400, "封面格式无效。") from error
    if not data or len(data) > MAX_COVER_BYTES:
        raise TeamError(413, "封面图片过大。")
    if data.startswith(b"\xff\xd8\xff") and header == "data:image/jpeg":
        return data, ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n") and header == "data:image/png":
        return data, ".png"
    raise TeamError(400, "只接受 JPG 或 PNG 封面。")


class LocalTeamStore:
    """同事本机身份与预选；身份按名字隔离，永久文件不保存视频地址或解密资料。"""

    def __init__(self, state_dir):
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.identity_file = self.state_dir / "团队选题身份.json"
        self.file_path = self.state_dir / "团队选题预选.json"
        self.lock_path = self.state_dir / "团队选题预选.lock"
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            changed = False
            for item in data["作品"].values():
                if item.get("uploadStatus") == "uploading":
                    item["uploadStatus"] = "failed"
                    item["failedStage"] = "upload"
                    item["error"] = "上传中断，请点重试"
                    changed = True
            if changed:
                atomic_write_json(self.file_path, data)

    def identity(self):
        data = read_json(self.identity_file, {})
        if not isinstance(data, dict):
            return {"role": "", "name": "", "accounts": [], "token": "", "colleagueId": ""}
        role = str(data.get("role") or "")
        if role not in ("leader", "colleague"):
            return {"role": "", "name": "", "accounts": [], "token": "", "colleagueId": ""}
        return {
            "role": role,
            "name": _clean_text(data.get("name"), 20, contacts=False),
            "accounts": [str(item)[:20] for item in (data.get("accounts") or []) if isinstance(item, str) and item.strip()],
            "token": str(data.get("token") or ""),
            "colleagueId": _clean_text(data.get("colleagueId"), 40, contacts=False),
        }

    def saved_colleague(self):
        data = read_json(self.identity_file, {})
        saved = data.get("savedColleague") if isinstance(data, dict) else None
        if not isinstance(saved, dict):
            return {"colleagueId": "", "resumeKey": "", "resumeToken": "", "name": "", "accounts": []}
        return {
            "colleagueId": _clean_text(saved.get("colleagueId"), 40, contacts=False),
            "resumeKey": str(saved.get("resumeKey") or ""),
            "resumeToken": str(saved.get("resumeToken") or ""),
            "name": _clean_text(saved.get("name"), 20, contacts=False),
            "accounts": [str(item)[:20] for item in (saved.get("accounts") or []) if isinstance(item, str) and item.strip()],
        }

    def save_colleague_backup(self, colleague_id, name, accounts, resume_key="", resume_token=""):
        cleaned_name = _clean_text(name, 20, contacts=False)
        cleaned_accounts = [str(item)[:20] for item in (accounts or []) if isinstance(item, str) and item.strip()]
        cid = _clean_text(colleague_id, 40, contacts=False)
        if not cid and not resume_token:
            return None
        existing = read_json(self.identity_file, {})
        if not isinstance(existing, dict):
            existing = {}
        prev = existing.get("savedColleague") if isinstance(existing.get("savedColleague"), dict) else {}
        prev_rk = str(prev.get("resumeKey") or "") if prev.get("colleagueId") == cid else ""
        rk = str(resume_key or prev_rk)
        rt = str(resume_token or "") if not rk else ""
        saved = {"colleagueId": cid, "resumeKey": rk, "name": cleaned_name, "accounts": cleaned_accounts}
        if rt:
            saved["resumeToken"] = rt
        existing["savedColleague"] = saved
        atomic_write_json(self.identity_file, existing)
        return saved

    def save_identity(self, role, name="", token="", accounts=None, colleague_id="", resume_key=""):
        if role not in ("leader", "colleague"):
            raise TeamError(400, "请选择领导或同事身份。")
        cleaned_name, cleaned_accounts = clean_profile(name, accounts or []) if role == "colleague" else ("领导", [])
        existing = read_json(self.identity_file, {})
        saved = existing.get("savedColleague") if isinstance(existing, dict) and isinstance(existing.get("savedColleague"), dict) else None
        cid = _clean_text(colleague_id, 40, contacts=False) if role == "colleague" else ""
        if role == "colleague":
            prev_rk = str(saved.get("resumeKey") or "") if saved and saved.get("colleagueId") == cid else ""
            rk = str(resume_key or prev_rk)
            prev_rt = str(saved.get("resumeToken") or "") if saved and saved.get("colleagueId") == cid and not rk else ""
            saved = {"colleagueId": cid, "resumeKey": rk, "name": cleaned_name, "accounts": cleaned_accounts}
            if prev_rt:
                saved["resumeToken"] = prev_rt
        identity = {
            "role": role, "name": cleaned_name, "accounts": cleaned_accounts,
            "token": str(token or ""),
            "colleagueId": cid,
        }
        if saved:
            identity["savedColleague"] = saved
        if role == "colleague" and not identity["token"]:
            raise TeamError(400, "同事身份资料不完整。")
        atomic_write_json(self.identity_file, identity)
        return identity

    def clear_identity(self):
        self.identity_file.unlink(missing_ok=True)

    def rename_owner(self, old_name, new_name):
        if old_name == new_name:
            return
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            changed = False
            for item in data["作品"].values():
                if item.get("owner") == old_name:
                    item["owner"] = new_name
                    item["updatedAt"] = _now_iso()
                    changed = True
            if changed:
                self._write_unlocked(data)

    def reconcile_accounts(self, owner, valid_accounts):
        accounts = [str(item) for item in (valid_accounts or []) if isinstance(item, str) and item]
        if not owner or not accounts:
            return
        valid = set(accounts)
        fallback = accounts[0]
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            changed = False
            for item in data["作品"].values():
                if item.get("owner") != owner:
                    continue
                if item.get("uploadStatus") not in ("uploading", "submitted") and item.get("account") not in valid:
                    item["account"] = fallback
                    item["updatedAt"] = _now_iso()
                    changed = True
            if changed:
                self._write_unlocked(data)

    def _read_unlocked(self):
        data = read_json(self.file_path, None)
        if not isinstance(data, dict) or not isinstance(data.get("作品"), dict):
            return {"版本": 1, "作品": {}}
        return data

    def _write_unlocked(self, data):
        data["更新时间"] = _now_iso()
        atomic_write_json(self.file_path, data)

    def list(self, owner):
        data = self._read_unlocked()
        rows = [dict(item) for item in data["作品"].values() if item.get("owner") == owner]
        return sorted(rows, key=lambda item: str(item.get("addedAt") or ""), reverse=True)

    def get(self, owner, work_id):
        item = self._read_unlocked()["作品"].get(str(work_id))
        return dict(item) if isinstance(item, dict) and item.get("owner") == owner else None

    def add(self, owner, work, radar_folder, account=""):
        if not owner:
            raise TeamError(403, "请先选择同事身份。")
        cleaned = clean_work(work)
        folder = _safe_relative_folder(radar_folder)
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            existing = data["作品"].get(cleaned["id"])
            if isinstance(existing, dict) and existing.get("owner") == owner:
                return False, dict(existing)
            if existing is not None:
                raise TeamError(409, "这条作品已在这台电脑另一位同事的预选里。")
            timestamp = _now_iso()
            item = {
                "owner": owner,
                "work": cleaned,
                "radarFolder": folder,
                "account": _clean_text(account, 20, contacts=False),
                "title": "",
                "note": "",
                "uploadStatus": "ready",
                "failedStage": "",
                "error": "",
                "submissionId": "",
                "addedAt": timestamp,
                "updatedAt": timestamp,
            }
            data["作品"][cleaned["id"]] = item
            self._write_unlocked(data)
            return True, dict(item)

    def update(self, owner, work_id, title=None, note=None, account=None):
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            item = data["作品"].get(str(work_id))
            if not isinstance(item, dict) or item.get("owner") != owner:
                raise TeamError(404, "这条作品不在你的预选里。")
            if item.get("uploadStatus") not in ("ready", "failed"):
                raise TeamError(409, "已经开始上传，负责账号不能再改。")
            if account is not None:
                item["account"] = _clean_text(account, 20, contacts=False)
            if title is not None:
                item["title"] = _clean_text(title, 200)
            if note is not None:
                item["note"] = _clean_text(note, 2000)
            item["updatedAt"] = _now_iso()
            self._write_unlocked(data)
            return dict(item)

    def remove(self, owner, work_id):
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            item = data["作品"].get(str(work_id))
            if not isinstance(item, dict) or item.get("owner") != owner:
                return False
            if item.get("uploadStatus") in ("queued", "processing", "uploading"):
                raise TeamError(409, "这条正在处理，等结束后再拿掉。")
            data["作品"].pop(str(work_id), None)
            self._write_unlocked(data)
            return True

    def begin(self, owner, work_ids):
        ids = list(dict.fromkeys(str(item) for item in work_ids))
        if not ids or len(ids) > 100:
            raise TeamError(400, "请选择要上传的预选视频。")
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            selected = []
            for work_id in ids:
                item = data["作品"].get(work_id)
                if not isinstance(item, dict) or item.get("owner") != owner:
                    raise TeamError(404, "有作品不在你的预选里，请刷新后重试。")
                if item.get("uploadStatus") in ("submitted", "queued", "processing", "uploading"):
                    raise TeamError(409, "有作品已经交过或正在处理。")
                selected.append(item)
            for item in selected:
                item.update({"uploadStatus": "queued", "failedStage": "", "error": "", "updatedAt": _now_iso()})
            self._write_unlocked(data)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        return [dict(item) for item in selected]

    def mark(self, owner, work_id, status, error="", failed_stage="", submission_id="", account=""):
        if status not in ("ready", "queued", "processing", "uploading", "submitted", "failed"):
            raise ValueError(status)
        with account_lock.lock(self.lock_path):
            data = self._read_unlocked()
            item = data["作品"].get(str(work_id))
            if not isinstance(item, dict) or item.get("owner") != owner:
                return None
            item["uploadStatus"] = status
            item["error"] = _clean_text(error, 500)
            item["failedStage"] = str(failed_stage or "")
            if submission_id:
                item["submissionId"] = str(submission_id)
            if account:
                item["account"] = _clean_text(account, 20, contacts=False)
            item["updatedAt"] = _now_iso()
            self._write_unlocked(data)
            return dict(item)


class TeamStore:
    """公共电脑上的团队选题记录、口令和文件；所有记录原子替换。"""

    def __init__(self, root, *, clock=time.time, free_bytes=None):
        self.root = Path(root).expanduser().resolve()
        self.videos_dir = self.root / "videos"
        self.covers_dir = self.root / "covers"
        self.temp_dir = self.root / "tmp"
        self.records_file = self.root / RECORDS_FILE
        self.password_file = self.root / PASSWORD_FILE
        self.sessions_file = self.root / SESSION_FILE
        self.lock_path = self.root / "团队选题.lock"
        self.clock = clock
        self.free_bytes = free_bytes or (lambda: shutil.disk_usage(self.root).free)
        self.pending = {}
        self.active_temps = set()
        self.pending_lock = threading.Lock()
        for folder in (self.root, self.videos_dir, self.covers_dir, self.temp_dir):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    def config(self):
        return {"leaderConfigured": self.password_file.is_file()}

    def _read_records_unlocked(self):
        data = read_json(self.records_file, None)
        if not isinstance(data, dict) or not isinstance(data.get("记录"), dict):
            return {"版本": 1, "记录": {}}
        return data

    def _read_sessions(self):
        data = read_json(self.sessions_file, None)
        if not isinstance(data, dict) or not isinstance(data.get("设备"), dict):
            return {"版本": 1, "设备": {}, "同事": {}}
        if not isinstance(data.get("同事"), dict):
            data["同事"] = {}
        return data

    @staticmethod
    def _token_digest(token):
        return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()

    @staticmethod
    def _assert_unique_name(data, name, exclude_digest="", exclude_colleague_id=""):
        folded = name.casefold()
        for digest, session in data["设备"].items():
            if digest == exclude_digest:
                continue
            if exclude_colleague_id and str(session.get("colleagueId") or "") == exclude_colleague_id:
                continue
            if session.get("role") == "colleague" and str(session.get("name") or "").casefold() == folded:
                raise TeamError(409, "已经有人叫这个名字，加个字区分一下。", "duplicate_name")

    def _new_session(self, role, name="", accounts=(), colleague_id=""):
        token = secrets.token_urlsafe(32)
        digest = self._token_digest(token)
        cid = str(colleague_id or ("col_" + secrets.token_hex(8))) if role == "colleague" else ""
        with account_lock.lock(self.lock_path):
            data = self._read_sessions()
            if role == "colleague":
                self._assert_unique_name(data, name)
            data["设备"][digest] = {
                "role": role, "name": name, "accounts": list(accounts),
                "colleagueId": cid, "createdAt": _now_iso(self.clock()),
            }
            atomic_write_json(self.sessions_file, data)
        return {"token": token, "role": role, "name": name, "accounts": list(accounts), "colleagueId": cid}

    def authenticate(self, token, role=None):
        session = self._read_sessions()["设备"].get(self._token_digest(token))
        if not isinstance(session, dict):
            raise TeamError(401, "登录已失效，请重新选择身份。")
        if role and session.get("role") != role:
            raise TeamError(403, "当前身份不能做这个操作。")
        accounts = [str(item) for item in (session.get("accounts") or []) if isinstance(item, str)]
        return {
            "role": str(session.get("role") or ""),
            "name": str(session.get("name") or ""),
            "accounts": accounts,
            "colleagueId": str(session.get("colleagueId") or ""),
        }

    def _ensure_resume_key_unlocked(self, data, cid, name, accounts, now_iso):
        entry = data["同事"].get(cid)
        if isinstance(entry, dict) and entry.get("resumeDigest"):
            return entry, ""
        rk = secrets.token_urlsafe(32)
        entry = {
            "resumeDigest": self._token_digest(rk),
            "name": name,
            "accounts": list(accounts),
            "createdAt": now_iso,
        }
        data["同事"][cid] = entry
        return entry, rk

    def issue_resume_key(self, token):
        digest = self._token_digest(token)
        with account_lock.lock(self.lock_path):
            data = self._read_sessions()
            session = data["设备"].get(digest)
            if not isinstance(session, dict):
                raise TeamError(401, "登录已失效，请重新选择身份。")
            if session.get("role") != "colleague":
                raise TeamError(403, "当前身份不能生成同事恢复凭据。")
            now_iso = _now_iso(self.clock())
            if not session.get("colleagueId"):
                session["colleagueId"] = "col_" + secrets.token_hex(8)
            cid = str(session["colleagueId"])
            name = str(session.get("name") or "")
            accounts = list(session.get("accounts") or [])
            prev = data["同事"].get(cid) if isinstance(data["同事"].get(cid), dict) else {}
            rk = secrets.token_urlsafe(32)
            data["同事"][cid] = {
                "resumeDigest": self._token_digest(rk),
                "name": name,
                "accounts": accounts,
                "createdAt": prev.get("createdAt") or session.get("createdAt") or now_iso,
                "updatedAt": now_iso,
            }
            atomic_write_json(self.sessions_file, data)
            return {"colleagueId": cid, "resumeKey": rk}

    def colleague_session(self, name, accounts, colleague_id="", resume_key="", resume_token=""):
        name, accounts = clean_profile(name, accounts)
        token = secrets.token_urlsafe(32)
        digest = self._token_digest(token)
        cid_in = _clean_text(colleague_id, 40, contacts=False)
        rk_in = str(resume_key or "")
        rt_in = str(resume_token or "")
        with account_lock.lock(self.lock_path):
            data = self._read_sessions()
            now_iso = _now_iso(self.clock())
            matched_cid = ""
            rk = ""
            existing = data["同事"].get(cid_in) if cid_in else None
            if (isinstance(existing, dict) and rk_in
                    and hmac.compare_digest(self._token_digest(rk_in), str(existing.get("resumeDigest") or ""))):
                matched_cid = cid_in
                rk = rk_in
            elif rt_in:
                tok_sess = data["设备"].get(self._token_digest(rt_in))
                tok_cid = str(tok_sess.get("colleagueId") or "") if isinstance(tok_sess, dict) else ""
                if (isinstance(tok_sess, dict) and tok_sess.get("role") == "colleague"
                        and tok_cid and (not cid_in or tok_cid == cid_in)):
                    matched_cid = tok_cid
            if matched_cid:
                self._assert_unique_name(data, name, exclude_colleague_id=matched_cid)
                cid = matched_cid
                existing = data["同事"].get(cid)
                if not isinstance(existing, dict) or not existing.get("resumeDigest") or not rk:
                    rk = secrets.token_urlsafe(32)
                    existing = {
                        "resumeDigest": self._token_digest(rk),
                        "name": name,
                        "accounts": list(accounts),
                        "createdAt": existing.get("createdAt") if isinstance(existing, dict) else now_iso,
                    }
                    data["同事"][cid] = existing
                old_name = str(existing.get("name") or "")
                existing["name"] = name
                existing["accounts"] = list(accounts)
                existing["updatedAt"] = now_iso
                for dev_digest in [k for k, v in data["设备"].items() if str(v.get("colleagueId") or "") == cid]:
                    data["设备"].pop(dev_digest, None)
                if old_name != name:
                    records = self._read_records_unlocked()
                    changed = False
                    for record in records["记录"].values():
                        if record.get("submitterId") == cid:
                            record["submitter"] = name
                            changed = True
                    if changed:
                        atomic_write_json(self.records_file, records)
            else:
                if rk_in or rt_in:
                    raise TeamError(
                        409,
                        "原来的同事身份凭证已失效，无法自动恢复原提交记录。请确认连接正常后重试，或联系维护的人处理。",
                        "resume_failed",
                    )
                self._assert_unique_name(data, name)
                cid = "col_" + secrets.token_hex(8)
                rk = secrets.token_urlsafe(32)
                data["同事"][cid] = {
                    "resumeDigest": self._token_digest(rk),
                    "name": name,
                    "accounts": list(accounts),
                    "createdAt": now_iso,
                }
            data["设备"][digest] = {
                "role": "colleague", "name": name, "accounts": list(accounts),
                "colleagueId": cid, "createdAt": now_iso,
            }
            atomic_write_json(self.sessions_file, data)
        return {
            "token": token, "role": "colleague", "name": name,
            "accounts": list(accounts), "colleagueId": cid, "resumeKey": rk,
        }

    def update_profile(self, token, name, accounts):
        name, accounts = clean_profile(name, accounts)
        digest = self._token_digest(token)
        with account_lock.lock(self.lock_path):
            sessions = self._read_sessions()
            current = sessions["设备"].get(digest)
            if not isinstance(current, dict) or current.get("role") != "colleague":
                raise TeamError(401, "登录已失效，请重新填写资料。")
            self._assert_unique_name(sessions, name, exclude_digest=digest)
            if not current.get("colleagueId"):
                current["colleagueId"] = "col_" + secrets.token_hex(8)
            cid = str(current["colleagueId"])
            now_iso = _now_iso(self.clock())
            old_name = str(current.get("name") or "")
            current["name"] = name
            current["accounts"] = accounts
            current["updatedAt"] = now_iso
            entry, rk = self._ensure_resume_key_unlocked(sessions, cid, name, accounts, now_iso)
            entry["name"] = name
            entry["accounts"] = list(accounts)
            entry["updatedAt"] = now_iso
            records = self._read_records_unlocked()
            changed = False
            if old_name != name:
                for record in records["记录"].values():
                    if self._record_belongs_to(record, current):
                        record["submitter"] = name
                        changed = True
            if changed:
                atomic_write_json(self.records_file, records)
            atomic_write_json(self.sessions_file, sessions)
            result = {
                "role": "colleague", "name": name, "accounts": accounts,
                "colleagueId": cid,
            }
            if rk:
                result["resumeKey"] = rk
            return result

    def _password_digest(self, password, salt, iterations=None):
        rounds = PASSWORD_ITERATIONS if iterations is None else int(iterations)
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), rounds).hex()

    def leader_session(self, password, confirmation=None):
        if not isinstance(password, str) or not password:
            raise TeamError(400, "请输入领导口令。")
        if len(password) > 128:
            raise TeamError(400, "领导口令不能超过 128 个字。")
        with account_lock.lock(self.lock_path):
            data = read_json(self.password_file, None)
            if not isinstance(data, dict):
                if password != confirmation:
                    raise TeamError(400, "两次输入的口令不一样。")
                salt = secrets.token_hex(16)
                data = {
                    "版本": 1,
                    "salt": salt,
                    "digest": self._password_digest(password, salt),
                    "iterations": PASSWORD_ITERATIONS,
                    "failures": 0,
                    "lockedUntil": 0,
                    "updatedAt": _now_iso(self.clock()),
                }
                atomic_write_json(self.password_file, data)
                sessions = self._read_sessions()
                old_leaders = [key for key, value in sessions["设备"].items() if value.get("role") == "leader"]
                for key in old_leaders:
                    sessions["设备"].pop(key, None)
                if old_leaders:
                    atomic_write_json(self.sessions_file, sessions)
            else:
                locked_until = float(data.get("lockedUntil") or 0)
                remaining = max(0, int(locked_until - self.clock()))
                if remaining:
                    raise TeamError(429, f"连续输错次数太多，请 {remaining} 秒后再试。", "leader_locked")
                salt = str(data.get("salt") or "")
                iterations = int(data.get("iterations") or PASSWORD_ITERATIONS)
                expected = str(data.get("digest") or "")
                try:
                    actual = self._password_digest(password, salt, iterations)
                except ValueError as error:
                    raise TeamError(500, "领导口令文件损坏，请联系维护的人。") from error
                if not hmac.compare_digest(actual, expected):
                    failures = int(data.get("failures") or 0) + 1
                    data["failures"] = failures
                    if failures >= 10:
                        data["lockedUntil"] = self.clock() + PASSWORD_LOCK_SECONDS
                    data["updatedAt"] = _now_iso(self.clock())
                    atomic_write_json(self.password_file, data)
                    if failures >= 10:
                        raise TeamError(429, "已连续输错 10 次，锁定 5 分钟。", "leader_locked")
                    raise TeamError(403, f"领导口令不对，还可再试 {10 - failures} 次。", "leader_password")
                data["failures"] = 0
                data["lockedUntil"] = 0
                data["updatedAt"] = _now_iso(self.clock())
                atomic_write_json(self.password_file, data)
        return self._new_session("leader", "领导")

    def revoke(self, token):
        digest = self._token_digest(token)
        with account_lock.lock(self.lock_path):
            data = self._read_sessions()
            session = data["设备"].pop(digest, None)
            if not isinstance(session, dict):
                return {"revoked": False, "colleagueId": "", "resumeKey": ""}
            cid = str(session.get("colleagueId") or "") if session.get("role") == "colleague" else ""
            rk = ""
            if cid:
                _, rk = self._ensure_resume_key_unlocked(
                    data, cid, str(session.get("name") or ""),
                    session.get("accounts") or [], _now_iso(self.clock()),
                )
            atomic_write_json(self.sessions_file, data)
            return {"revoked": True, "colleagueId": cid, "resumeKey": rk}

    @staticmethod
    def _record_belongs_to(record, session):
        record_cid = str(record.get("submitterId") or "")
        session_cid = str(session.get("colleagueId") or "")
        return bool(record_cid) and bool(session_cid) and record_cid == session_cid

    @staticmethod
    def _public_record(record):
        result = {
            key: value for key, value in record.items()
            if key not in ("videoSha256", "coverExt", "submitterId", "pendingFileDelete")
        }
        result["videoAvailable"] = bool(record.get("videoName")) and not record.get("videoExpired")
        result.pop("videoName", None)
        result["hasCover"] = bool(record.get("hasCover"))
        return result

    @classmethod
    def _summary_record(cls, record):
        result = cls._public_record(record)
        result["hasScript"] = bool(result.pop("script", ""))
        return result

    def _duplicate_unlocked(self, data, session, work_id):
        for record in data["记录"].values():
            if str((record.get("work") or {}).get("id") or "") != str(work_id):
                continue
            if self._record_belongs_to(record, session):
                if record.get("status") == "rejected":
                    raise TeamError(409, "已驳回，不能再提交。", "own_rejected")
                raise TeamError(409, "已经交过。", "own_duplicate")
            raise TeamError(409, f"{record.get('submitter') or '另一位同事'}已经交过。", "other_duplicate")

    def work_status(self, session, work_ids):
        if session["role"] != "colleague":
            raise TeamError(403, "只有同事能检查预选状态。")
        if not isinstance(work_ids, list) or len(work_ids) > 200:
            raise TeamError(400, "作品编号列表无效。")
        with account_lock.lock(self.lock_path):
            data = self._read_records_unlocked()
            result = {}
            for raw_id in work_ids:
                work_id = str(raw_id)
                try:
                    self._duplicate_unlocked(data, session, work_id)
                    result[work_id] = {"state": "available", "message": ""}
                except TeamError as error:
                    result[work_id] = {"state": error.code, "message": str(error)}
            return result

    def _check_capacity(self, video_size):
        if type(video_size) is not int or not 0 < video_size <= MAX_VIDEO_BYTES:
            raise TeamError(413, "单个视频不能超过 1GB。", "video_too_large")
        try:
            free = int(self.free_bytes())
        except OSError as error:
            raise TeamError(503, "暂时读不到公共电脑剩余空间，请联系维护的人。") from error
        if free < MIN_FREE_BYTES or free - video_size < MIN_FREE_BYTES:
            raise TeamError(507, SAFE_SPACE_MESSAGE, "space_full")

    def prepare(self, session, metadata):
        if session["role"] != "colleague":
            raise TeamError(403, "只有同事能提交选题。")
        if not isinstance(metadata, dict) or set(metadata) - PREPARE_FIELDS:
            raise TeamError(400, "提交内容含有不接受的字段。")
        if set(metadata) - {"cover"} != PREPARE_FIELDS - {"cover"}:
            raise TeamError(400, "提交内容不完整。")
        work = clean_work(metadata.get("work"))
        script = _clean_text(metadata.get("script"), MAX_SCRIPT_BYTES * 2)
        if not script.strip() or len(script.encode("utf-8")) > MAX_SCRIPT_BYTES:
            raise TeamError(400, "口播稿为空或过大。")
        title = _clean_text(metadata.get("title"), 200)
        note = _clean_text(metadata.get("note"), 2000)
        account = _clean_text(metadata.get("account"), 20, contacts=False)
        if account not in (session.get("accounts") or []):
            raise TeamError(403, "请选一个你负责的账号。")
        cover, cover_ext = _decode_cover(metadata.get("cover"))
        self._check_capacity(metadata.get("videoSize"))
        with account_lock.lock(self.lock_path):
            data = self._read_records_unlocked()
            self._duplicate_unlocked(data, session, work["id"])
        upload_id = secrets.token_urlsafe(32)
        pending = {
            "uploadId": upload_id,
            "sessionId": session.get("colleagueId") or session["name"],
            "sessionName": session["name"],
            "account": account,
            "work": work,
            "title": title,
            "note": note,
            "script": script,
            "cover": cover,
            "coverExt": cover_ext,
            "videoSize": metadata["videoSize"],
            "createdAt": self.clock(),
        }
        with self.pending_lock:
            self.pending[upload_id] = pending
            while len(self.pending) > 100:
                self.pending.pop(next(iter(self.pending)))
        return upload_id

    def _pending_for(self, session, upload_id):
        with self.pending_lock:
            pending = self.pending.get(str(upload_id or ""))
        expected_id = session.get("colleagueId") or session.get("name")
        if not isinstance(pending, dict) or pending.get("sessionId") != expected_id:
            raise TeamError(404, "这次上传已失效，请重新提交。")
        return pending

    def upload_video(self, session, upload_id, stream, length):
        if session["role"] != "colleague":
            raise TeamError(403, "只有同事能提交视频。")
        pending = self._pending_for(session, upload_id)
        if pending["account"] not in (session.get("accounts") or []):
            raise TeamError(403, "这个账号已不在你的负责范围，请修改预选后再上传。")
        if type(length) is not int or length != pending["videoSize"]:
            raise TeamError(400, "视频大小与提交资料不一致。")
        self._check_capacity(length)
        handle, temp_name = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=self.temp_dir)
        temp_path = Path(temp_name)
        with self.pending_lock:
            self.active_temps.add(temp_path.name)
        digest = hashlib.sha256()
        remaining = length
        try:
            with os.fdopen(handle, "wb") as output:
                while remaining:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        raise TeamError(400, "上传中断，请重试。")
                    output.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())
            if remaining or temp_path.stat().st_size != length:
                raise TeamError(400, "视频没有传完整，请重试。")
            submission_id = secrets.token_urlsafe(18)
            video_name = submission_id + ".mp4"
            final_path = self.videos_dir / video_name
            with account_lock.lock(self.lock_path):
                data = self._read_records_unlocked()
                self._duplicate_unlocked(data, session, pending["work"]["id"])
                self._check_capacity(length)
                os.replace(temp_path, final_path)
                cover_written = False
                try:
                    if pending["cover"]:
                        (self.covers_dir / (submission_id + pending["coverExt"])).write_bytes(pending["cover"])
                        cover_written = True
                    timestamp = self.clock()
                    record = {
                        "id": submission_id,
                        "work": pending["work"],
                        "title": pending["title"],
                        "note": pending["note"],
                        "script": pending["script"],
                        "submitter": session["name"],
                        "submitterId": str(session.get("colleagueId") or ""),
                        "account": pending["account"],
                        "submittedAt": _now_iso(timestamp),
                        "submittedTs": timestamp,
                        "status": "pending",
                        "reason": "",
                        "decidedAt": "",
                        "videoName": video_name,
                        "videoSize": length,
                        "videoSha256": digest.hexdigest(),
                        "videoExpired": False,
                        "videoExpiredReason": "",
                        "hasCover": cover_written,
                        "coverExt": pending["coverExt"] if cover_written else "",
                    }
                    data["记录"][submission_id] = record
                    atomic_write_json(self.records_file, data)
                except BaseException:
                    final_path.unlink(missing_ok=True)
                    for extension in (".jpg", ".png"):
                        (self.covers_dir / (submission_id + extension)).unlink(missing_ok=True)
                    raise
            with self.pending_lock:
                self.pending.pop(upload_id, None)
            return self._public_record(record)
        finally:
            with self.pending_lock:
                self.active_temps.discard(temp_path.name)
            temp_path.unlink(missing_ok=True)

    def list_records(self, session, status="", person="", account="", *, include_script=False, offset=0, limit=0):
        if status and status not in ("pending", "confirmed", "rejected"):
            raise TeamError(400, "审批状态无效。")
        data = self._read_records_unlocked()
        counts = {"pending": 0, "confirmed": 0, "rejected": 0}
        visible = [
            record for record in data["记录"].values()
            if session["role"] == "leader" or self._record_belongs_to(record, session)
        ]
        for record in visible:
            if record.get("status") in counts:
                counts[record["status"]] += 1
        scoped = [record for record in visible if not status or record.get("status") == status]
        names = sorted({str(record.get("submitter") or "") for record in scoped if record.get("submitter")})
        accounts = sorted({str(record.get("account") or "") for record in scoped if record.get("account")})
        matched = []
        for record in scoped:
            if person and session["role"] == "leader" and record.get("submitter") != person:
                continue
            if account and session["role"] == "leader" and record.get("account") != account:
                continue
            matched.append(record)
        matched.sort(key=lambda item: float(item.get("submittedTs") or 0), reverse=(status != "pending"))
        total = len(matched)
        if limit and limit > 0:
            safe_offset = max(0, int(offset))
            safe_limit = min(200, int(limit))
            page = matched[safe_offset:safe_offset + safe_limit]
            has_more = safe_offset + len(page) < total
        else:
            safe_offset = 0
            safe_limit = 0
            page = matched
            has_more = False
        formatter = self._public_record if include_script else self._summary_record
        return {
            "records": [formatter(record) for record in page],
            "counts": counts,
            "total": total,
            "offset": safe_offset,
            "limit": safe_limit,
            "hasMore": has_more,
            "names": names if session["role"] == "leader" else [],
            "accounts": accounts if session["role"] == "leader" else [],
        }

    def get_record(self, session, record_id):
        record = self._read_records_unlocked()["记录"].get(str(record_id or ""))
        if not isinstance(record, dict):
            raise TeamError(404, "找不到这条提交记录。")
        if session["role"] != "leader" and not self._record_belongs_to(record, session):
            raise TeamError(403, "只能看自己交过的结果。")
        return record

    def get_public_record(self, session, record_id):
        return self._public_record(self.get_record(session, record_id))

    def decide(self, session, record_id, decision, reason=""):
        if session["role"] != "leader":
            raise TeamError(403, "只有领导能审批。")
        if decision not in ("confirmed", "rejected"):
            raise TeamError(400, "审批结果无效。")
        with account_lock.lock(self.lock_path):
            data = self._read_records_unlocked()
            record = data["记录"].get(str(record_id or ""))
            if not isinstance(record, dict):
                raise TeamError(404, "找不到这条提交记录。")
            if record.get("status") != "pending":
                raise TeamError(409, "这条已经看过了。")
            record["status"] = decision
            record["reason"] = _clean_text(reason, 1000) if decision == "rejected" else ""
            record["decidedAt"] = _now_iso(self.clock())
            if decision == "rejected":
                record["videoName"] = ""
                record["hasCover"] = False
                record["videoExpired"] = True
                record["videoExpiredReason"] = "领导已驳回"
                record["script"] = ""
                record["pendingFileDelete"] = True
            atomic_write_json(self.records_file, data)
            if decision == "rejected" and self._try_delete_record_files(str(record.get("id") or "")):
                record.pop("pendingFileDelete", None)
                try:
                    atomic_write_json(self.records_file, data)
                except OSError:
                    pass
            return self._public_record(record)

    def _try_delete_record_files(self, record_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", record_id):
            return True
        ok = True
        for path in (self.videos_dir / (record_id + ".mp4"), *(self.covers_dir / (record_id + ext) for ext in (".jpg", ".png"))):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                ok = False
        return ok

    def cleanup(self, *, startup=False):
        cutoff = self.clock() - VIDEO_RETENTION_SECONDS
        changed = False
        with account_lock.lock(self.lock_path):
            data = self._read_records_unlocked()
            referenced = set()
            for record in data["记录"].values():
                record_id = str(record.get("id") or "")
                if record.get("pendingFileDelete") and self._try_delete_record_files(record_id):
                    record.pop("pendingFileDelete", None)
                    changed = True
                if (record.get("videoName") and not record.get("videoExpired")
                        and float(record.get("submittedTs") or 0) <= cutoff):
                    try:
                        (self.videos_dir / (record_id + ".mp4")).unlink(missing_ok=True)
                        record["videoName"] = ""
                        record["videoExpired"] = True
                        record["videoExpiredReason"] = "视频已过期清理"
                        changed = True
                    except OSError:
                        pass
                if record.get("videoName") and not record.get("videoExpired"):
                    referenced.add(record_id + ".mp4")
            if changed:
                atomic_write_json(self.records_file, data)
            for path in self.videos_dir.glob("*.mp4"):
                if path.name not in referenced:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
        cutoff_temp = self.clock() - 3600
        with self.pending_lock:
            active = set(self.active_temps)
        for path in self.temp_dir.glob(".upload-*.tmp"):
            if path.name in active:
                continue
            try:
                if startup or path.stat().st_mtime < cutoff_temp:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        with self.pending_lock:
            self.pending = {key: value for key, value in self.pending.items() if value["createdAt"] >= cutoff_temp}

    def media_path(self, session, record_id, kind="video"):
        record = self.get_record(session, record_id)
        if kind == "cover":
            if not record.get("hasCover") or record.get("coverExt") not in (".jpg", ".png"):
                raise TeamError(404, "这条没有保存封面。")
            path = self.covers_dir / (str(record["id"]) + record["coverExt"])
        else:
            if kind == "download" and session["role"] != "leader":
                raise TeamError(403, "只有领导能存到自己电脑。")
            if kind == "download" and record.get("status") != "confirmed":
                raise TeamError(403, "只有已通过的选题能存到领导电脑。")
            if record.get("videoExpired") or not record.get("videoName"):
                raise TeamError(410, record.get("videoExpiredReason") or "视频已过期清理。")
            path = self.videos_dir / (str(record["id"]) + ".mp4")
        resolved = path.resolve()
        if self.root not in resolved.parents or not resolved.is_file() or resolved.is_symlink():
            raise TeamError(404, "找不到这条视频文件。")
        return record, resolved


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise TeamError(403, "公司电脑地址发生了跳转，已拒绝。")


class TeamClient:
    """只访问启动包写好的公司地址，不跟随跳转，不经过系统上网设置。"""

    def __init__(self, base_url, token="", requester=None):
        self.base_url = str(base_url or "").rstrip("/")
        self.token = str(token or "")
        self.requester = requester
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def request(self, path, *, data=None, raw=None, length=None, token=None, timeout=15):
        if not self.base_url:
            raise TeamError(503, "这台工作台还没有公司电脑地址，请联系维护的人。")
        headers = {"User-Agent": "wxc-team-workbench"}
        auth = self.token if token is None else token
        if auth:
            headers["Authorization"] = "Bearer " + auth
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            body = raw
            headers["Content-Type"] = "video/mp4"
            headers["Content-Length"] = str(length)
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method="POST" if body is not None else "GET")
        try:
            if self.requester is not None:
                response = self.requester(req, timeout=timeout)
            else:
                response = self.opener.open(req, timeout=timeout)
            with response as resp:
                content = resp.read(MAX_COVER_BYTES + MAX_SCRIPT_BYTES + 1024 * 1024)
                status = int(getattr(resp, "status", 200))
        except urllib.error.HTTPError as error:
            content = error.read(65536)
            status = error.code
        except TeamError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            raise TeamError(503, "连不上公共电脑，请确认在公司网络，并请维护的人确认下载页已开启。") from error
        try:
            payload = json.loads(content.decode("utf-8")) if content else {}
        except (UnicodeError, ValueError) as error:
            raise TeamError(502, "公共电脑返回了无法识别的内容。") from error
        if status >= 400:
            raise TeamError(status, str(payload.get("error") or "公共电脑没有接受这次操作。"), str(payload.get("errorCode") or ""))
        return payload

    def config(self):
        return self.request("/api/team/config")

    def colleague_session(self, name, accounts, colleague_id="", resume_key="", resume_token=""):
        payload = {"name": name, "accounts": accounts}
        if colleague_id:
            payload["colleagueId"] = colleague_id
        if resume_key:
            payload["resumeKey"] = resume_key
        elif resume_token:
            payload["resumeToken"] = resume_token
        return self.request("/api/team/session/colleague", data=payload, token="")

    def update_profile(self, name, accounts):
        return self.request("/api/team/profile", data={"name": name, "accounts": accounts})

    def check_works(self, ids):
        return self.request("/api/team/check-works", data={"ids": ids})["status"]

    def record(self, record_id):
        return self.request("/api/team/record?id=" + quote(str(record_id or "")))

    def records(self):
        first = self.request("/api/team/records?offset=0&limit=100")
        if not first.get("hasMore"):
            return first
        combined = list(first.get("records") or [])
        page = first
        offset = int(page.get("offset") or 0) + len(page.get("records") or [])
        while page.get("hasMore"):
            page = self.request(f"/api/team/records?offset={offset}&limit=100")
            rows = page.get("records") or []
            if not rows:
                break
            combined.extend(rows)
            offset += len(rows)
        first["records"] = combined
        first["hasMore"] = False
        return first

    def submit(self, metadata, video_path):
        upload_id = self.request("/api/team/submissions/prepare", data=metadata)["uploadId"]
        with Path(video_path).open("rb") as handle:
            return self.request(
                "/api/team/submissions/video?uploadId=" + upload_id,
                raw=handle,
                length=metadata["videoSize"],
                timeout=120,
            )["record"]


def lan_ipv4_addresses():
    """运行时找本机局域网数字地址，不写死电脑名或 IP。"""
    found = []
    probes = [("192.168.1.1", 80), ("10.0.0.1", 80)]
    for target in probes:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(target)
            address = sock.getsockname()[0]
            if address not in found:
                found.append(address)
        except OSError:
            pass
        finally:
            sock.close()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = item[4][0]
            if address not in found:
                found.append(address)
    except OSError:
        pass
    import ipaddress
    private_networks = (
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
    )
    return [address for address in found
            if any(ipaddress.ip_address(address) in network for network in private_networks)]


def mobile_team_url(company_origin, addresses=None):
    parts = urlsplit(company_origin)
    candidates = lan_ipv4_addresses() if addresses is None else list(addresses)
    if not candidates:
        raise TeamError(503, "没找到公共电脑的局域网数字地址，请检查公司网络。")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    default = (parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)
    return f"{parts.scheme}://{candidates[0]}{'' if default else ':' + str(port)}/team/"
