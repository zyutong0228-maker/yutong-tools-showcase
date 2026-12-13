"""测试期间拦下打开文件、打开程序、弹系统窗口的动作。只给自动测试用，正式代码不导入。"""
import os
import shlex
import subprocess
import webbrowser
from pathlib import PurePath, PureWindowsPath

MESSAGE = "测试里不允许真的打开文件或程序"
BLOCKED_PROGRAMS = frozenset({"open", "osascript", "xdg-open", "explorer", "explorer.exe"})


class GuiLaunchBlocked(AssertionError):
    pass


def program_name(args):
    """取命令里要运行的程序名（小写、去路径）。"""
    if isinstance(args, (str, bytes, os.PathLike)):
        text = os.fsdecode(args)
        try:
            parts = shlex.split(text)
        except ValueError:
            parts = text.split()
        first = parts[0] if parts else ""
    else:
        seq = list(args)
        first = os.fsdecode(seq[0]) if seq else ""
    name = PureWindowsPath(first).name if "\\" in first else PurePath(first).name
    return name.lower()


def is_gui_command(args):
    return program_name(args) in BLOCKED_PROGRAMS


_saved = None
_depth = 0


def install():
    """可重复调用，最后一次 uninstall 才真正还原。"""
    global _saved, _depth
    _depth += 1
    if _depth > 1:
        return
    real_popen = subprocess.Popen

    class GuardedPopen(real_popen):
        def __init__(self, args, *a, **kw):
            if is_gui_command(args):
                raise GuiLaunchBlocked(f"{MESSAGE}：{args!r}")
            super().__init__(args, *a, **kw)

    def refuse(*a, **kw):
        raise GuiLaunchBlocked(f"{MESSAGE}：{a!r}")

    _saved = {
        "Popen": real_popen,
        "web": (webbrowser.open, webbrowser.open_new, webbrowser.open_new_tab),
        "startfile": getattr(os, "startfile", None),
    }
    subprocess.Popen = GuardedPopen  # subprocess.run / check_output 都经过它
    webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = refuse
    if _saved["startfile"] is not None:
        os.startfile = refuse


def uninstall():
    global _saved, _depth
    _depth = max(0, _depth - 1)
    if _depth or _saved is None:
        return
    subprocess.Popen = _saved["Popen"]
    webbrowser.open, webbrowser.open_new, webbrowser.open_new_tab = _saved["web"]
    if _saved["startfile"] is not None:
        os.startfile = _saved["startfile"]
    _saved = None
