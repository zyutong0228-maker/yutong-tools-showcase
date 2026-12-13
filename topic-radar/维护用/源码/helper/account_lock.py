"""账号名单双协议锁：新版稳定句柄锁 + 新旧版都识别的短期占用标记。"""

import contextlib
import errno
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from wxc import service
from wxc.util import UserError

if os.name == "nt":
    import msvcrt
else:
    import fcntl


_GUARD = threading.Lock()
_THREAD_LOCKS = {}


def guard_path(lock_path):
    """持久句柄锁与旧版按路径判断的 .lock 标记分开，正常退出后旧版立即可写。"""
    path = Path(lock_path).expanduser().resolve()
    return path.with_suffix(".guard") if path.suffix == ".lock" else path.with_name(path.name + ".guard")


def _thread_lock(key):
    with _GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.Lock())


def _try_lock(handle):
    if os.name == "nt":
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError as err:
            if err.errno in (errno.EACCES, errno.EDEADLOCK, getattr(errno, "EDEADLK", errno.EDEADLOCK)):
                return False
            raise
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as err:
        if err.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise


def _unlock(handle):
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _pid_alive(pid):
    try:
        return bool(service.pid_alive(pid))
    except (OSError, ValueError):
        return True


@contextlib.contextmanager
def _handle_lock(path, timeout, message):
    """稳定文件只承载 OS 锁状态，进程退出自动释放，不删除文件路径。"""
    thread_lock = _thread_lock(str(path))
    if not thread_lock.acquire(timeout=timeout):
        raise UserError(message)
    handle = None
    try:
        handle = open(path, "a+b")
        if os.name == "nt":
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
        deadline = time.monotonic() + timeout
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise UserError(message)
            time.sleep(0.1)
        try:
            yield
        finally:
            _unlock(handle)
    finally:
        if handle is not None:
            handle.close()
        thread_lock.release()


def _read_marker(path):
    try:
        return path.read_text(encoding="utf-8"), path.stat().st_mtime
    except FileNotFoundError:
        return None, None


def _marker_is_stale(path, raw, mtime):
    """完整死进程标记可回收；旧式空标记归属未知，不按年龄判死。"""
    parts = raw.strip().split()
    if parts:
        try:
            owner_pid = int(parts[0])
        except ValueError:
            owner_pid = 0
        if owner_pid > 0:
            return not _pid_alive(owner_pid)
    return False


@contextlib.contextmanager
def _legacy_marker(path, timeout, message):
    """旧版可见的短期标记；调用方已持有新版 guard，因此新版回收者不会互相删锁。"""
    deadline = time.monotonic() + timeout
    owner = f"{os.getpid()} {secrets.token_hex(12)}"
    while True:
        handle = -1
        temp_name = ""
        try:
            handle, temp_name = tempfile.mkstemp(prefix=".account-lock-", dir=str(path.parent))
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                handle = -1
                stream.write(owner)
            # 原子硬链接：锁路径出现时就已有完整 PID，不存在新版空标记登记窗口。
            os.link(temp_name, path)
            break
        except FileExistsError:
            raw, mtime = _read_marker(path)
            if raw is None:
                continue
            if _marker_is_stale(path, raw, mtime):
                try:
                    # 内容或时间变化说明另一持有者正在登记，不能按旧观察删除。
                    if _read_marker(path) == (raw, mtime):
                        path.unlink()
                        continue
                except FileNotFoundError:
                    continue
            if time.monotonic() >= deadline:
                raise UserError(message)
            time.sleep(0.1)
        finally:
            if handle >= 0:
                os.close(handle)
            if temp_name:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
    try:
        yield
    finally:
        try:
            if path.read_text(encoding="utf-8") == owner:
                path.unlink()
        except FileNotFoundError:
            pass


def _directory_marker_stale(path, owner_file):
    """只有新版会建立目录标记；当前新版持有 guard，空目录或中断登记可安全恢复。"""
    try:
        entries = list(path.iterdir())
        raw = owner_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        entries = list(path.iterdir())
        raw = ""
    if not entries:
        return True
    if any(item != owner_file for item in entries):
        return False
    parts = raw.strip().split()
    try:
        owner_pid = int(parts[0])
    except (ValueError, IndexError):
        owner_pid = 0
    return owner_pid <= 0 or not _pid_alive(owner_pid)


def _remove_directory_marker(path, owner_file):
    try:
        owner_file.unlink()
    except FileNotFoundError:
        pass
    try:
        path.rmdir()
        return True
    except OSError:
        return False


@contextlib.contextmanager
def _directory_marker(path, timeout, message):
    """博主池新版目录标记：旧版 unlink 目录会失败，不能按年龄抢走新版活锁。"""
    deadline = time.monotonic() + timeout
    owner = f"{os.getpid()} {secrets.token_hex(12)}"
    owner_file = path / "owner"
    while True:
        try:
            path.mkdir()
            break
        except FileExistsError:
            if path.is_dir():
                if _directory_marker_stale(path, owner_file):
                    if _remove_directory_marker(path, owner_file):
                        continue
            else:
                raw, mtime = _read_marker(path)
                if raw is None:
                    continue
                if _marker_is_stale(path, raw, mtime):
                    try:
                        if _read_marker(path) == (raw, mtime):
                            path.unlink()
                            continue
                    except FileNotFoundError:
                        continue
            if time.monotonic() >= deadline:
                raise UserError(message)
            time.sleep(0.1)
    try:
        owner_file.write_text(owner, encoding="utf-8")
        yield
    finally:
        try:
            if owner_file.read_text(encoding="utf-8") == owner:
                owner_file.unlink()
            path.rmdir()
        except FileNotFoundError:
            pass


@contextlib.contextmanager
def lock(lock_path, timeout=60, busy_message=None, legacy_directory=False):
    """新版间由稳定 guard 互斥；博主池可用目录标记阻止旧版超龄删除活锁。"""
    path = Path(lock_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    message = busy_message or "账号名单正被另一个任务使用，请等它结束再试。"
    with _handle_lock(guard_path(path), timeout, message):
        marker = _directory_marker if legacy_directory else _legacy_marker
        with marker(path, timeout, message):
            yield
