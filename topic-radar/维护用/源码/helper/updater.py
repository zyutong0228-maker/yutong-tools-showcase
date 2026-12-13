#!/usr/bin/env python3
"""启动包差异下载、退出后替换与中断恢复。仅使用标准库，可独立由启动脚本调用。"""

import argparse
import hashlib
import json
import os
import posixpath
import re
import secrets
import shutil
import stat
import sys
import threading
import time
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode, urlsplit

MANIFEST_PATH = "runtime/update-manifest.json"
UPDATE_DIR = ".wxc-update"
STAGING_DIR = "staging"
BACKUP_DIR = "backup"
JOURNAL_FILE = "journal.json"
STATUS_FILE = "status.json"
RESTART_EXIT_CODE = 42
MANIFEST_FORMAT = 1
MAX_MANIFEST_BYTES = 64 * 1024 * 1024


class UpdateError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def safe_relative_path(value):
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise UpdateError("unsafe_path", "文件路径无效")
    if "\\" in value or value.startswith("/") or "\x00" in value:
        raise UpdateError("unsafe_path", "文件路径无效")
    parts = value.split("/")
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        raise UpdateError("unsafe_path", "文件路径无效")
    if any(ord(char) < 32 for char in value):
        raise UpdateError("unsafe_path", "文件路径无效")
    return PurePosixPath(value).as_posix()


def _validate_sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise UpdateError("bad_manifest", "更新信息无效")
    return value


def _validate_target(value):
    if (not isinstance(value, str) or not value or value.startswith("/") or "\\" in value
            or "\x00" in value):
        raise UpdateError("bad_manifest", "更新信息无效")
    return value


def validate_manifest(payload):
    if not isinstance(payload, dict) or payload.get("format") != MANIFEST_FORMAT:
        raise UpdateError("bad_manifest", "更新信息无效")
    version = payload.get("package_version")
    platform = payload.get("platform")
    raw_files = payload.get("files")
    if (not isinstance(version, str) or not version.strip() or len(version) > 100
            or not isinstance(platform, str) or not re.fullmatch(r"[a-z0-9_-]+", platform)
            or not isinstance(raw_files, list) or len(raw_files) > 200000):
        raise UpdateError("bad_manifest", "更新信息无效")
    files = []
    seen = set()
    for raw in raw_files:
        if not isinstance(raw, dict):
            raise UpdateError("bad_manifest", "更新信息无效")
        path = safe_relative_path(raw.get("path"))
        if path in seen or path in (MANIFEST_PATH, UPDATE_DIR) or path.startswith(UPDATE_DIR + "/"):
            raise UpdateError("bad_manifest", "更新信息无效")
        seen.add(path)
        size = raw.get("size")
        mode = raw.get("mode", 0o644)
        kind = raw.get("type", "file")
        if (type(size) is not int or size < 0 or type(mode) is not int
                or not 0 <= mode <= 0o777 or kind not in ("file", "symlink")):
            raise UpdateError("bad_manifest", "更新信息无效")
        entry = {
            "path": path,
            "size": size,
            "sha256": _validate_sha(raw.get("sha256")),
            "version": version,
            "mode": mode,
            "type": kind,
            "requires_full_package": raw.get("requires_full_package") is True,
        }
        if kind == "symlink":
            entry["target"] = _validate_target(raw.get("target"))
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), entry["target"]))
            if resolved in ("", ".", "..") or resolved.startswith("../"):
                raise UpdateError("bad_manifest", "更新信息无效")
        files.append(entry)
    return {
        "format": MANIFEST_FORMAT,
        "package_version": version.strip(),
        "platform": platform,
        "files": files,
    }


def manifest_from_archive(archive, top, platform, package_version):
    files = []
    prefix = top.rstrip("/") + "/"
    for info in archive.infolist():
        if info.is_dir() or not info.filename.startswith(prefix):
            continue
        rel = safe_relative_path(info.filename[len(prefix):])
        if rel == MANIFEST_PATH:
            continue
        data = archive.read(info.filename)
        unix_mode = (info.external_attr >> 16) & 0o170777
        kind = "symlink" if stat.S_ISLNK(unix_mode) else "file"
        entry = {
            "path": rel,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "version": package_version,
            "mode": unix_mode & 0o777 or 0o644,
            "type": kind,
            "requires_full_package": bool(
                platform == "windows"
                and (rel == "启动工作台助手.bat" or rel.startswith("runtime/python/"))
            ),
        }
        if kind == "symlink":
            entry["target"] = _validate_target(data.decode("utf-8"))
        files.append(entry)
    return validate_manifest({
        "format": MANIFEST_FORMAT,
        "package_version": package_version,
        "platform": platform,
        "files": sorted(files, key=lambda item: item["path"]),
    })


def manifest_bytes(manifest):
    return (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def read_manifest(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise UpdateError("bad_manifest", "本机更新信息无效") from error
    return validate_manifest(payload)


def entries_by_path(manifest):
    return {entry["path"]: entry for entry in manifest["files"]}


def plan_update(local_manifest, remote_manifest):
    local = validate_manifest(local_manifest)
    remote = validate_manifest(remote_manifest)
    if local["platform"] != remote["platform"]:
        raise UpdateError("wrong_platform", "启动包和电脑型号不一致")
    old = entries_by_path(local)
    new = entries_by_path(remote)
    changed = []
    for path, entry in new.items():
        previous = old.get(path)
        if previous is None or any(previous.get(key) != entry.get(key) for key in ("sha256", "type", "mode")):
            changed.append(entry)
    deleted = [entry for path, entry in old.items() if path not in new]
    changed.sort(key=lambda item: item["path"])
    deleted.sort(key=lambda item: item["path"])
    return {
        "currentVersion": local["package_version"],
        "latestVersion": remote["package_version"],
        "platform": remote["platform"],
        "files": changed,
        "deleted": deleted,
        "downloadCount": len(changed),
        "downloadBytes": sum(entry["size"] for entry in changed),
        "deletedCount": len(deleted),
        "requiresFullPackage": any(entry["requires_full_package"] for entry in (*changed, *deleted)),
    }


def _update_root(root):
    base = Path(root)
    update_dir = base / UPDATE_DIR
    if update_dir.is_symlink():
        raise UpdateError("unsafe_path", "更新目录异常")
    update_dir.mkdir(parents=True, exist_ok=True)
    if update_dir.is_symlink():
        raise UpdateError("unsafe_path", "更新目录异常")
    return update_dir


def _remove_path(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _remove_tree(path):
    path = Path(path)
    if path.is_symlink():
        raise UpdateError("unsafe_path", "更新目录异常")
    if path.exists():
        shutil.rmtree(path)


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}-{secrets.token_hex(6)}.tmp"
    try:
        temp.write_bytes(manifest_bytes(payload) if "files" in payload else
                         (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _safe_target(root, relative, *, mkdir=False):
    rel = safe_relative_path(relative)
    base = Path(root).resolve()
    target = base.joinpath(*rel.split("/"))
    current = base
    parts = rel.split("/")
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise UpdateError("unsafe_path", "本机文件路径异常")
        if mkdir:
            current.mkdir(exist_ok=True)
        if current.exists() and not current.is_dir():
            raise UpdateError("unsafe_path", "本机文件路径异常")
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _hash_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _matches_entry(path, entry):
    path = Path(path)
    try:
        if entry["type"] == "symlink":
            if not path.is_symlink():
                return False
            data = os.readlink(path).encode("utf-8")
            return len(data) == entry["size"] and hashlib.sha256(data).hexdigest() == entry["sha256"]
        if path.is_symlink() or not path.is_file():
            return False
        return path.stat().st_size == entry["size"] and _hash_file(path) == entry["sha256"]
    except OSError:
        return False


def trusted_update_url(url):
    # 公司下载页在局域网里用普通地址（http）；完整启动包也是从同一个地址下的，
    # 所以更新允许 http 和 https，但地址不能带账号密码，跳转也不能换到别的地址。
    parts = urlsplit(url)
    return (parts.scheme in ("http", "https") and bool(parts.hostname)
            and parts.username is None and parts.password is None)


def _origin(parts):
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


class _UpdateRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (not trusted_update_url(newurl)
                or _origin(urlsplit(newurl)) != _origin(urlsplit(req.full_url))):
            raise UpdateError("update_origin", "更新地址有变化，请联系维护同事")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_update_url(request, *, timeout):
    if not trusted_update_url(request.full_url):
        raise UpdateError("update_origin", "更新需要公司下载页的地址")
    return urllib.request.build_opener(_UpdateRedirect()).open(request, timeout=timeout)


def _default_file_fetcher(url, destination, expected_size, *, cancel=None, on_chunk=None):
    request = urllib.request.Request(url, headers={"User-Agent": "wxc-workbench-update"})
    downloaded = 0
    try:
        with open_update_url(request, timeout=30) as response, Path(destination).open("wb") as handle:
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateError("cancelled", "更新已取消")
                chunk = response.read(min(256 * 1024, expected_size - downloaded + 1))
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > expected_size:
                    raise UpdateError("checksum", "下载内容不对，请重试")
                handle.write(chunk)
                if on_chunk:
                    on_chunk(len(chunk))
        if downloaded != expected_size:
            raise UpdateError("download_failed", "下载中断，请联网重试")
    except UpdateError:
        raise
    except (OSError, ValueError) as error:
        raise UpdateError("offline", "连上公司 WiFi 再更新") from error


def _download_and_check(fetcher, url, destination, entry, *, cancel=None, on_chunk=None):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        fetcher(url, destination, entry["size"], cancel=cancel, on_chunk=on_chunk)
        if not destination.is_file() or destination.stat().st_size != entry["size"] or _hash_file(destination) != entry["sha256"]:
            raise UpdateError("checksum", "下载内容不对，请重试")
    except Exception:
        try:
            destination.unlink()
        except OSError:
            pass
        raise


def prepare_update(root, remote_manifest, asset_base_url, *, file_fetcher=None, cancel=None, on_progress=None):
    manifest_path = _safe_target(root, MANIFEST_PATH)
    if manifest_path.is_symlink():
        raise UpdateError("unsafe_path", "本机更新路径异常")
    local = read_manifest(manifest_path)
    remote = validate_manifest(remote_manifest)
    plan = plan_update(local, remote)
    if plan["requiresFullPackage"]:
        raise UpdateError("full_package", "这次更新要下完整包")
    stage = _update_root(root) / STAGING_DIR
    if stage.exists():
        _remove_tree(stage)
    (stage / "files").mkdir(parents=True)
    _atomic_json(stage / "local.json", local)
    _atomic_json(stage / "remote.json", remote)
    total = plan["downloadBytes"]
    downloaded = 0
    fetcher = file_fetcher or _default_file_fetcher

    def progress(completed):
        if on_progress:
            on_progress({
                "downloadedBytes": downloaded,
                "totalBytes": total,
                "completedFiles": completed,
                "totalFiles": plan["downloadCount"],
                "percent": 100 if not total else min(99, int(downloaded * 100 / total)),
            })

    try:
        for index, entry in enumerate(plan["files"]):
            if cancel is not None and cancel.is_set():
                raise UpdateError("cancelled", "更新已取消")
            destination = stage / "files" / Path(*entry["path"].split("/"))
            url = asset_base_url.rstrip("/") + "/api/update/file?" + urlencode({
                "platform": remote["platform"], "path": entry["path"],
            })
            before = downloaded

            def on_chunk(size):
                nonlocal downloaded
                downloaded += size
                progress(index)

            _download_and_check(fetcher, url, destination, entry, cancel=cancel, on_chunk=on_chunk)
            downloaded = before + entry["size"]
            progress(index + 1)
        _atomic_json(stage / "ready.json", {
            "format": 1,
            "targetVersion": remote["package_version"],
            "createdAt": int(time.time()),
        })
        progress(plan["downloadCount"])
        return plan
    except Exception:
        _remove_tree(stage)
        raise


def _write_status(root, status, **fields):
    payload = {"status": status, "time": int(time.time()), **fields}
    _atomic_json(_update_root(root) / STATUS_FILE, payload)


def read_status(root):
    try:
        path = Path(root) / UPDATE_DIR / STATUS_FILE
        if path.is_symlink():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _restore_journal(root, journal):
    backup = _update_root(root) / BACKUP_DIR
    operations = journal.get("operations")
    if not isinstance(operations, list):
        raise UpdateError("recovery_failed", "更新备份损坏，请下完整包")
    errors = []
    for operation in reversed(operations):
        rel = operation.get("path")
        old = operation.get("old")
        new = operation.get("new")
        try:
            target = _safe_target(root, rel, mkdir=True)
            old_present = operation.get("oldPresent") is True
            old_entry = validate_manifest({"format": 1, "package_version": "v", "platform": "p", "files": [old]})["files"][0] if old else None
            new_entry = validate_manifest({"format": 1, "package_version": "v", "platform": "p", "files": [new]})["files"][0] if new else None
            saved = backup / "files" / Path(*safe_relative_path(rel).split("/"))
            if old_entry is not None and old_present:
                if saved.exists() or saved.is_symlink():
                    if target.exists() or target.is_symlink():
                        _remove_path(target)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(saved, target)
                elif not _matches_entry(target, old_entry):
                    raise OSError("旧文件未找到")
            elif old_entry is None and new_entry is not None:
                if _matches_entry(target, new_entry):
                    _remove_path(target)
        except (OSError, UpdateError) as error:
            errors.append(f"{rel}: {error}")
    saved_manifest = backup / "manifest.json"
    if saved_manifest.is_file():
        try:
            manifest = read_manifest(saved_manifest)
            _atomic_json(_safe_target(root, MANIFEST_PATH, mkdir=True), manifest)
        except (OSError, UpdateError) as error:
            errors.append(f"{MANIFEST_PATH}: {error}")
    if errors:
        raise UpdateError("recovery_failed", "旧版恢复失败，请下完整包：" + "；".join(errors[-3:]))


def _preflight(root, local, remote, stage):
    plan = plan_update(local, remote)
    if plan["requiresFullPackage"]:
        raise UpdateError("full_package", "这次更新要下完整包")
    old = entries_by_path(local)
    operations = []
    for entry in plan["files"]:
        rel = entry["path"]
        target = _safe_target(root, rel)
        previous = old.get(rel)
        if previous is None:
            if target.exists() or target.is_symlink():
                raise UpdateError("local_changed", "本机文件有改动，请下完整包")
        elif not _matches_entry(target, previous):
            raise UpdateError("local_changed", "本机文件有改动，请下完整包")
        staged = stage / "files" / Path(*rel.split("/"))
        if not _matches_entry(staged, entry):
            raise UpdateError("checksum", "下载内容不对，请重试")
        operations.append({"path": rel, "old": previous, "new": entry, "oldPresent": previous is not None})
    for previous in plan["deleted"]:
        rel = previous["path"]
        target = _safe_target(root, rel)
        present = target.exists() or target.is_symlink()
        if present and not _matches_entry(target, previous):
            raise UpdateError("local_changed", "本机文件有改动，请下完整包")
        operations.append({"path": rel, "old": previous, "new": None, "oldPresent": present})
    return operations


def _apply_ready(root):
    stage = _update_root(root) / STAGING_DIR
    ready = stage / "ready.json"
    if not ready.is_file():
        return {"applied": False}
    local = read_manifest(stage / "local.json")
    remote = read_manifest(stage / "remote.json")
    operations = _preflight(root, local, remote, stage)
    update_dir = _update_root(root)
    backup = update_dir / BACKUP_DIR
    if backup.exists():
        _remove_tree(backup)
    (backup / "files").mkdir(parents=True)
    _atomic_json(backup / "manifest.json", local)
    journal_path = update_dir / JOURNAL_FILE
    journal = {"phase": "applying", "operations": operations, "index": 0}
    _atomic_json(journal_path, journal)
    for index, operation in enumerate(operations):
        journal["index"] = index
        journal["phase"] = "moving"
        _atomic_json(journal_path, journal)
        rel = operation["path"]
        target = _safe_target(root, rel, mkdir=True)
        if operation["oldPresent"]:
            saved = backup / "files" / Path(*rel.split("/"))
            saved.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target, saved)
        journal["phase"] = "installing"
        _atomic_json(journal_path, journal)
        new = operation["new"]
        if new is not None:
            staged = stage / "files" / Path(*rel.split("/"))
            if new["type"] == "symlink":
                temp = target.parent / f".wxc-link-{secrets.token_hex(6)}.tmp"
                os.symlink(staged.read_text(encoding="utf-8"), temp)
                os.replace(temp, target)
            else:
                os.replace(staged, target)
                os.chmod(target, new["mode"])
            if not _matches_entry(target, new):
                raise UpdateError("install_failed", "更新写入失败，请重试")
        journal["phase"] = "done"
        _atomic_json(journal_path, journal)
    _atomic_json(_safe_target(root, MANIFEST_PATH, mkdir=True), remote)
    journal["phase"] = "committed"
    _atomic_json(journal_path, journal)
    _write_status(root, "updated", fromVersion=local["package_version"], toVersion=remote["package_version"])
    _remove_tree(stage)
    journal_path.unlink(missing_ok=True)
    return {"applied": True, "version": remote["package_version"], "fileCount": len(operations)}


def apply_pending(root):
    update_dir = _update_root(root)
    journal_path = update_dir / JOURNAL_FILE
    stage = update_dir / STAGING_DIR
    try:
        if journal_path.is_file():
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            if journal.get("phase") == "committed":
                if stage.exists():
                    _remove_tree(stage)
                journal_path.unlink()
                return {"applied": True, "recovered": False}
            _restore_journal(root, journal)
            if stage.exists():
                _remove_tree(stage)
            journal_path.unlink()
            _write_status(root, "failed", code="interrupted", error="更新中断，已恢复旧版")
            return {"applied": False, "recovered": True}
        result = _apply_ready(root)
        return {**result, "recovered": False}
    except (UpdateError, OSError, ValueError) as error:
        code = error.code if isinstance(error, UpdateError) else "install_failed"
        message = error.message if isinstance(error, UpdateError) else "更新写入失败，请重试"
        if journal_path.is_file():
            try:
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
                if journal.get("phase") == "committed":
                    if stage.exists():
                        _remove_tree(stage)
                    journal_path.unlink()
                    return {"applied": True, "recovered": False}
                _restore_journal(root, journal)
                if stage.exists():
                    _remove_tree(stage)
                journal_path.unlink()
                _write_status(root, "failed", code=code, error=message)
                return {"applied": False, "recovered": True, "error": message, "code": code}
            except (UpdateError, OSError, ValueError) as recovery_error:
                _write_status(root, "recovery_failed", code="recovery_failed", error=str(recovery_error))
                raise UpdateError("recovery_failed", "旧版恢复失败，请下完整包") from recovery_error
        if stage.exists():
            _remove_tree(stage)
        _write_status(root, "failed", code=code, error=message)
        if isinstance(error, UpdateError):
            raise
        raise UpdateError(code, message) from error


def restore_latest_backup(root):
    update_dir = _update_root(root)
    if (update_dir / JOURNAL_FILE).is_file():
        return apply_pending(root)
    backup = update_dir / BACKUP_DIR
    saved_manifest = backup / "manifest.json"
    if not saved_manifest.is_file():
        raise UpdateError("no_backup", "没有可恢复的旧版")
    old = read_manifest(saved_manifest)
    current_path = _safe_target(root, MANIFEST_PATH)
    if current_path.is_symlink():
        raise UpdateError("unsafe_path", "本机更新路径异常")
    current = read_manifest(current_path)
    old_entries = entries_by_path(old)
    current_entries = entries_by_path(current)
    operations = []
    for rel in sorted(set(old_entries) | set(current_entries)):
        previous = old_entries.get(rel)
        latest = current_entries.get(rel)
        if previous and latest and all(previous[key] == latest[key] for key in ("sha256", "type", "mode")):
            continue
        target = _safe_target(root, rel)
        if (target.exists() or target.is_symlink()) and (latest is None or not _matches_entry(target, latest)):
            raise UpdateError("local_changed", "本机文件有改动，请下完整包")
        saved = backup / "files" / Path(*rel.split("/"))
        old_present = previous is not None and (saved.exists() or saved.is_symlink())
        if previous is not None and old_present and not _matches_entry(saved, previous):
            raise UpdateError("recovery_failed", "更新备份损坏，请下完整包")
        operations.append({"path": rel, "old": previous, "new": latest, "oldPresent": old_present})
    _restore_journal(root, {"operations": operations})
    stage = update_dir / STAGING_DIR
    if stage.exists():
        _remove_tree(stage)
    _write_status(root, "rolled_back", toVersion=old["package_version"])
    return {"applied": False, "recovered": True, "version": old["package_version"]}


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--startup", action="store_true")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--restore", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = restore_latest_backup(args.root) if args.restore else apply_pending(args.root)
    except UpdateError as error:
        print(error.message, flush=True)
        return 2 if error.code == "recovery_failed" else 1
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


class UpdateJob:
    def __init__(self, owner, root, remote_manifest, asset_base_url, *, file_fetcher=None, on_complete=None):
        self.id = secrets.token_urlsafe(24)
        self.owner = owner
        self.root = Path(root)
        self.remote_manifest = remote_manifest
        self.asset_base_url = asset_base_url
        self.file_fetcher = file_fetcher
        self.on_complete = on_complete
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self.progress = {
            "downloadedBytes": 0, "totalBytes": 0, "completedFiles": 0, "totalFiles": 0, "percent": 0,
        }
        self.error = ""
        self.error_code = ""
        self.ready = False
        self.plan = None

    def run(self):
        try:
            self.plan = prepare_update(
                self.root, self.remote_manifest, self.asset_base_url,
                file_fetcher=self.file_fetcher, cancel=self.cancelled, on_progress=self._progress,
            )
            with self._lock:
                self.ready = True
                self.progress["percent"] = 100
        except UpdateError as error:
            with self._lock:
                self.error = error.message
                self.error_code = error.code
        except Exception as error:
            with self._lock:
                self.error = "更新下载失败，请重试"
                self.error_code = type(error).__name__
        finally:
            self.done.set()
            if self.on_complete:
                self.on_complete(self)

    def _progress(self, info):
        with self._lock:
            self.progress = dict(info)

    def snapshot(self):
        with self._lock:
            return {
                "id": self.id,
                "done": self.done.is_set(),
                "ready": self.ready,
                "restartRequired": self.ready,
                "error": self.error,
                "errorCode": self.error_code,
                **self.progress,
            }


if __name__ == "__main__":
    raise SystemExit(cli())
