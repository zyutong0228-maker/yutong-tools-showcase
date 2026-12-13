"""Windows 子进程统一隐藏控制台，按字节接收并解码输出。"""

import locale
import subprocess
import sys


def windows_process_options(options):
    if sys.platform == "win32":
        options["creationflags"] = options.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return options


def decode_windows_output(raw):
    if not isinstance(raw, bytes):
        return raw or ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    encoding = getattr(locale, "getencoding", locale.getpreferredencoding)()
    encodings = ("utf-8-sig", encoding, "gb18030")
    for encoding in dict.fromkeys(encodings):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode(encoding, errors="replace")


def run_command(*args, text=None, **kwargs):
    if sys.platform != "win32":
        if text is not None:
            kwargs["text"] = text
        return subprocess.run(*args, **kwargs)
    try:
        result = subprocess.run(*args, **windows_process_options(kwargs))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        if text:
            error.stdout = decode_windows_output(error.stdout)
            error.stderr = decode_windows_output(error.stderr)
        raise
    if text:
        if result.stdout is not None:
            result.stdout = decode_windows_output(result.stdout)
        if result.stderr is not None:
            result.stderr = decode_windows_output(result.stderr)
    return result
