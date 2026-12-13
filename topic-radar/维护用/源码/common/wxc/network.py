"""电脑上网设置（系统代理）的读取、备份和恢复。

下载器启动时会把系统代理改成 127.0.0.1:2023，停止时必须改回原样。
旧版只备份了 HTTP/HTTPS 两项；这里把常见的几项都备份：
- macOS：所有已启用网络服务的网页代理、安全网页代理、SOCKS 代理、自动代理网址、自动发现、绕过列表
- Windows：当前用户的 ProxyEnable、ProxyServer、ProxyOverride、AutoConfigURL，改完通知系统刷新
- Linux GNOME：mode、autoconfig-url、ignore-hosts、http/https/socks 的主机和端口
"""

import re
import shutil
import subprocess
import urllib.parse

from .paths import IS_LINUX, IS_MACOS, IS_WINDOWS, PROXY_PORT
from .util import UserError

OUR_HOSTS = {"127.0.0.1", "localhost"}


def _run(command, check=True):
    completed = subprocess.run(command, text=True, capture_output=True)
    if check and completed.returncode != 0:
        raise UserError(f"命令失败：{' '.join(command)}：{(completed.stderr or completed.stdout).strip()}")
    return completed.stdout


# ---------------- macOS ----------------

_MAC_KINDS = {
    "网页代理": ("-getwebproxy", "-setwebproxy", "-setwebproxystate"),
    "安全网页代理": ("-getsecurewebproxy", "-setsecurewebproxy", "-setsecurewebproxystate"),
    "SOCKS代理": ("-getsocksfirewallproxy", "-setsocksfirewallproxy", "-setsocksfirewallproxystate"),
}


def _mac_services():
    output = _run(["networksetup", "-listallnetworkservices"])
    services = []
    for line in output.splitlines()[1:]:
        name = line.strip()
        if name and not name.startswith("*"):
            services.append(name)
    return services


def _mac_fields(output):
    fields = {}
    for line in output.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _mac_proxy(flag, service):
    fields = _mac_fields(_run(["networksetup", flag, service]))
    port_text = fields.get("Port", "")
    return {
        "开启": fields.get("Enabled") == "Yes",
        "服务器": fields.get("Server", ""),
        "端口": int(port_text) if port_text.isdigit() else 0,
    }


def _mac_snapshot():
    services = {}
    for service in _mac_services():
        item = {}
        for kind, (get_flag, _, _) in _MAC_KINDS.items():
            item[kind] = _mac_proxy(get_flag, service)
        auto_fields = _mac_fields(_run(["networksetup", "-getautoproxyurl", service]))
        url_value = auto_fields.get("URL", "")
        item["自动代理"] = {
            "开启": auto_fields.get("Enabled") == "Yes",
            "网址": "" if url_value in ("(null)", "") else url_value,
        }
        discovery = _run(["networksetup", "-getproxyautodiscovery", service])
        item["自动发现"] = "On" in discovery
        bypass = _run(["networksetup", "-getproxybypassdomains", service])
        item["绕过列表"] = [] if "aren't any" in bypass else [line.strip() for line in bypass.splitlines() if line.strip()]
        services[service] = item
    return {"后端": "macos", "服务": services}


def _url_points_to_us(url):
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
        port = parsed.port
    except ValueError:
        return False
    return (parsed.hostname or "").lower() in OUR_HOSTS and port == PROXY_PORT


def _mac_restore(snapshot):
    active = set(_mac_services())
    for service, item in snapshot["服务"].items():
        if service not in active:
            continue
        for kind, (_, set_flag, state_flag) in _MAC_KINDS.items():
            value = item.get(kind) or {}
            if value.get("服务器"):
                _run(["networksetup", set_flag, service, value["服务器"], str(value.get("端口") or 0)])
            _run(["networksetup", state_flag, service, "on" if value.get("开启") else "off"])
        auto = item.get("自动代理") or {}
        if auto.get("网址"):
            _run(["networksetup", "-setautoproxyurl", service, auto["网址"]])
        _run(["networksetup", "-setautoproxystate", service, "on" if auto.get("开启") else "off"])
        _run(["networksetup", "-setproxyautodiscovery", service, "on" if item.get("自动发现") else "off"])
        bypass = item.get("绕过列表") or []
        _run(["networksetup", "-setproxybypassdomains", service] + (bypass or ["Empty"]))


def _mac_turn_off_ours(snapshot):
    """备份里记录的就是采集代理时，无法知道原样，只能把指向本机采集代理的项关掉。"""
    for service, item in snapshot["服务"].items():
        for kind, (_, _, state_flag) in _MAC_KINDS.items():
            value = item.get(kind) or {}
            if value.get("开启") and value.get("服务器") in OUR_HOSTS and value.get("端口") == PROXY_PORT:
                _run(["networksetup", state_flag, service, "off"])
        auto = item.get("自动代理") or {}
        if auto.get("开启") and _url_points_to_us(auto.get("网址")):
            _run(["networksetup", "-setautoproxystate", service, "off"])


# ---------------- Windows ----------------

_WIN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_WIN_VALUES = ["ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL"]


def _win_snapshot():
    import winreg

    values = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_KEY) as key:
        for name in _WIN_VALUES:
            try:
                value, kind = winreg.QueryValueEx(key, name)
                values[name] = {"存在": True, "值": value, "类型": kind}
            except FileNotFoundError:
                values[name] = {"存在": False}
    return {"后端": "windows", "注册表": values}


def _win_notify():
    try:
        import ctypes

        internet_set_option = ctypes.windll.Wininet.InternetSetOptionW
        internet_set_option(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        internet_set_option(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH
    except Exception:
        pass


def _win_restore(snapshot):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        for name, item in snapshot["注册表"].items():
            if item.get("存在"):
                winreg.SetValueEx(key, name, 0, item["类型"], item["值"])
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    _win_notify()


def _win_servers_are_ours(server):
    """ProxyServer 可能是 "127.0.0.1:2023"，也可能是 "http=127.0.0.1:2023;https=127.0.0.1:2023"。
    逐项拆开，主机和端口都精确等于本机采集代理才算。"""
    entries = [part.split("=", 1)[-1].strip() for part in str(server or "").split(";") if part.strip()]
    if not entries:
        return False
    for entry in entries:
        entry = re.sub(r"^\w+://", "", entry)
        host, _, port = entry.rpartition(":")
        if host.lower() not in OUR_HOSTS or port != str(PROXY_PORT):
            return False
    return True


def _win_turn_off_ours(snapshot):
    import winreg

    server = str((snapshot["注册表"].get("ProxyServer") or {}).get("值") or "")
    if _win_servers_are_ours(server):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
        _win_notify()


# ---------------- Linux GNOME ----------------

_GNOME_KEYS = [
    ("org.gnome.system.proxy", "mode"),
    ("org.gnome.system.proxy", "autoconfig-url"),
    ("org.gnome.system.proxy", "ignore-hosts"),
    ("org.gnome.system.proxy.http", "host"),
    ("org.gnome.system.proxy.http", "port"),
    ("org.gnome.system.proxy.https", "host"),
    ("org.gnome.system.proxy.https", "port"),
    ("org.gnome.system.proxy.socks", "host"),
    ("org.gnome.system.proxy.socks", "port"),
]


def _gsettings(*args):
    if not shutil.which("gsettings"):
        raise UserError("这台 Linux 没有 gsettings。目前只支持 GNOME 桌面的代理设置，没有改动网络")
    return _run(["gsettings", *args]).strip()


def _linux_snapshot():
    values = {f"{schema} {key}": _gsettings("get", schema, key) for schema, key in _GNOME_KEYS}
    return {"后端": "gnome", "设置": values}


def _linux_restore(snapshot):
    for name, value in snapshot["设置"].items():
        schema, key = name.split(" ", 1)
        if key != "mode":
            _gsettings("set", schema, key, value)
    _gsettings("set", "org.gnome.system.proxy", "mode", snapshot["设置"]["org.gnome.system.proxy mode"])


def set_linux_local_proxy():
    for kind in ["http", "https"]:
        _gsettings("set", f"org.gnome.system.proxy.{kind}", "host", "'127.0.0.1'")
        _gsettings("set", f"org.gnome.system.proxy.{kind}", "port", str(PROXY_PORT))
    _gsettings("set", "org.gnome.system.proxy", "mode", "'manual'")


def _gnome_is_ours(settings):
    host = settings.get("org.gnome.system.proxy.http host", "").strip("'\" ")
    port = settings.get("org.gnome.system.proxy.http port", "").strip()
    port = port.split()[-1] if port else ""
    return "manual" in settings.get("org.gnome.system.proxy mode", "") and host in OUR_HOSTS and port == str(PROXY_PORT)


def _linux_turn_off_ours(snapshot):
    settings = snapshot["设置"]
    if _gnome_is_ours(settings):
        _gsettings("set", "org.gnome.system.proxy", "mode", "'none'")


# ---------------- 对外接口 ----------------

def backend_name():
    if IS_MACOS:
        return "macOS 网络设置"
    if IS_WINDOWS:
        return "Windows 当前用户代理设置"
    if IS_LINUX:
        return "GNOME 代理设置"
    return "不支持"


def snapshot():
    if IS_MACOS:
        return _mac_snapshot()
    if IS_WINDOWS:
        return _win_snapshot()
    if IS_LINUX:
        return _linux_snapshot()
    raise UserError("这个系统暂不支持自动备份和恢复上网设置")


def restore(saved):
    backend = saved.get("后端")
    if backend == "macos":
        _mac_restore(saved)
    elif backend == "windows":
        _win_restore(saved)
    elif backend == "gnome":
        _linux_restore(saved)
    else:
        raise UserError("上网设置备份的格式认不出来，没有改动网络")


def turn_off_ours(current):
    backend = current.get("后端")
    if backend == "macos":
        _mac_turn_off_ours(current)
    elif backend == "windows":
        _win_turn_off_ours(current)
    elif backend == "gnome":
        _linux_turn_off_ours(current)


def points_to_us(snap):
    """当前设置里是否有项指向本机采集代理 127.0.0.1:2023。"""
    backend = snap.get("后端")
    if backend == "macos":
        for item in snap["服务"].values():
            for kind in _MAC_KINDS:
                value = item.get(kind) or {}
                if value.get("开启") and value.get("服务器") in OUR_HOSTS and value.get("端口") == PROXY_PORT:
                    return True
            auto = item.get("自动代理") or {}
            if auto.get("开启") and _url_points_to_us(auto.get("网址")):
                return True
        return False
    if backend == "windows":
        values = snap["注册表"]
        enabled = (values.get("ProxyEnable") or {}).get("值")
        server = str((values.get("ProxyServer") or {}).get("值") or "")
        return bool(enabled) and _win_servers_are_ours(server)
    if backend == "gnome":
        return _gnome_is_ours(snap["设置"])
    return False


def _mac_service_same(expected, actual):
    if not isinstance(actual, dict):
        return False
    for kind in _MAC_KINDS:
        exp = expected.get(kind) or {}
        act = actual.get(kind) or {}
        if bool(exp.get("开启")) != bool(act.get("开启")):
            return False
        if exp.get("开启") or exp.get("服务器"):
            if (exp.get("服务器") or "") != (act.get("服务器") or "") or int(exp.get("端口") or 0) != int(act.get("端口") or 0):
                return False
    exp_auto = expected.get("自动代理") or {}
    act_auto = actual.get("自动代理") or {}
    if bool(exp_auto.get("开启")) != bool(act_auto.get("开启")):
        return False
    if exp_auto.get("开启") or exp_auto.get("网址"):
        if (exp_auto.get("网址") or "") != (act_auto.get("网址") or ""):
            return False
    if bool(expected.get("自动发现")) != bool(actual.get("自动发现")):
        return False
    if (expected.get("绕过列表") or []) != (actual.get("绕过列表") or []):
        return False
    return True


def same(a, b):
    """比较两份设置是否一致（用于恢复后核对）。"""
    if a.get("后端") != b.get("后端"):
        return False
    if a.get("后端") == "macos":
        a_services = a.get("服务") or {}
        b_services = b.get("服务") or {}
        return bool(a_services) and all(
            name in b_services and _mac_service_same(item, b_services[name])
            for name, item in a_services.items()
        )
    if a.get("后端") == "windows":
        if not (a.get("注册表") or {}):
            return False
        def simple(snap):
            return {k: (v.get("存在"), v.get("值")) for k, v in snap["注册表"].items()}
        return simple(a) == simple(b)
    if a.get("后端") == "gnome":
        return bool(a.get("设置")) and a == b
    return a == b


def describe(snap):
    """用大白话描述当前上网设置，给用户看。"""
    lines = []
    backend = snap.get("后端")
    if backend == "macos":
        for service, item in snap["服务"].items():
            parts = []
            for kind in _MAC_KINDS:
                value = item.get(kind) or {}
                if value.get("开启"):
                    parts.append(f"{kind} {value.get('服务器')}:{value.get('端口')}")
            if (item.get("自动代理") or {}).get("开启"):
                parts.append(f"自动代理 {item['自动代理'].get('网址')}")
            lines.append(f"{service}：" + ("、".join(parts) if parts else "没开代理（直连）"))
    elif backend == "windows":
        values = snap["注册表"]
        enabled = (values.get("ProxyEnable") or {}).get("值")
        server = (values.get("ProxyServer") or {}).get("值") or ""
        pac = (values.get("AutoConfigURL") or {}).get("值") or ""
        text = f"代理 {server}" if enabled else "没开代理（直连）"
        if pac:
            text += f"；自动代理脚本 {pac}"
        lines.append(text)
    elif backend == "gnome":
        settings = snap["设置"]
        lines.append(f"模式 {settings.get('org.gnome.system.proxy mode')}，HTTP {settings.get('org.gnome.system.proxy.http host')}:{settings.get('org.gnome.system.proxy.http port')}")
    return lines
