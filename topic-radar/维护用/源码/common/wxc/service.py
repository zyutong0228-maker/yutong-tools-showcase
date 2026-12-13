"""下载器服务：专用证书、启动、复用、停止，以及上网设置的备份状态。

规则：
- 每台电脑一个运行目录，一张专用证书，一份队列数据库。
- 服务已在运行就复用，绝不启动第二个。
- 上网设置备份只在“没有待恢复的备份”时写，避免把采集代理当成原样备份（旧版的断网 bug）。
- 停止时逐项核对：进程退出、2022/2023 端口关闭、上网设置和备份一致，如实报告。
"""

import csv
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .system_command import run_command, windows_process_options
from . import network
from .api import Api
from .paths import (API_PORT, IS_LINUX, IS_MACOS, IS_WINDOWS, PLATFORM, PROXY_PORT, ensure_runtime,
                    find_tool, host_architecture, legacy_runtimes, runtime_dir)
from .util import StructuredUserError, UserError, atomic_write_json, now, read_json, say, scrub

CERT_NAME = "Team Local Channels CA"
SCRIPT_MARKER = "WXC_MANAGED_GLOBAL_SCRIPT"


@contextmanager
def runtime_lock(wait=False):
    """同一运行目录内，技能、工作台和双击下载共用一把锁。"""
    path = ensure_runtime() / "network-session.lock"
    with path.open("a+b") as handle:
        if IS_WINDOWS:
            import msvcrt

            def lock():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def lock():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        while True:
            try:
                lock()
                break
            except OSError as error:
                if not wait:
                    raise UserError("工作台或技能正在用下载工具，请稍后再试") from error
                time.sleep(0.5)
        # 关闭句柄会释放锁。不要删除锁文件，否则两个进程可能锁住不同文件。
        yield


def global_script_target(runtime=None):
    return (runtime or runtime_dir()) / "global.js"


def bundled_global_script():
    return Path(__file__).resolve().parent / "inject" / "global.js"


def bundled_script_version():
    bundled = bundled_global_script()
    if not bundled.is_file():
        return "1"
    text = bundled.read_text(encoding="utf-8", errors="replace")
    match = re.search(r'SCRIPT_VERSION\s*=\s*["\'](\d+)["\']', text)
    return match.group(1) if match else "1"


def inspect_global_script(runtime=None):
    target = global_script_target(runtime)
    bundled = bundled_global_script()
    if not target.is_file():
        return {"路径": str(target), "存在": False, "状态": "未安装", "说明": "关键词搜视频前需要安装一次全局脚本"}
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return {"路径": str(target), "存在": True, "状态": "无法读取", "说明": str(error)}
    if SCRIPT_MARKER not in text:
        return {
            "路径": str(target),
            "存在": True,
            "状态": "存在非本工具脚本",
            "说明": f"检测到已有非本工具的 {target.name}，为了不覆盖你自己的脚本，没有改动它",
        }
    if bundled.is_file() and text != bundled.read_text(encoding="utf-8"):
        return {"路径": str(target), "存在": True, "状态": "需更新", "说明": "全局脚本有更新，可运行 env install-script 升级"}
    return {"路径": str(target), "存在": True, "状态": "已安装", "说明": "已安装本工具管理的全局脚本"}


def _probe_keyword_search(api, script_info, alive, connected):
    status_name = script_info.get("状态")
    if status_name == "未安装":
        return {"可用": False, "状态码": "script_missing", "说明": "还没安装关键词搜索脚本（env install-script）"}
    if status_name == "存在非本工具脚本":
        return {"可用": False, "状态码": "script_conflict", "说明": script_info.get("说明") or "已有非本工具脚本"}
    if status_name not in ("已安装", "需更新"):
        return {"可用": False, "状态码": "script_unreadable", "说明": script_info.get("说明") or "脚本无法读取"}
    if not alive:
        return {"可用": False, "状态码": "downloader_stopped", "说明": "下载器当前空闲，开始任务后会启动"}
    if not connected:
        return {"可用": False, "状态码": "channels_disconnected", "说明": "微信里的视频号页面还没连上"}
    try:
        data = api.probe_radar()
    except (UserError, json.JSONDecodeError) as error:
        return {"可用": False, "状态码": "probe_error", "说明": scrub(error)}
    if not isinstance(data, dict) or data.get("wxc_shim") != 1:
        return {
            "可用": False,
            "状态码": "wechat_restart_required",
            "说明": "脚本已装好，但微信还没加载它。请完全退出电脑微信再重开一次，打开视频号页面后再试",
        }
    if data.get("errCode") not in (0, None):
        return {
            "可用": False,
            "状态码": "scene19_unavailable",
            "说明": scrub(data.get("errMsg") or f"探活返回错误码 {data.get('errCode')}"),
        }
    if not data.get("has_finder_search"):
        return {
            "可用": False,
            "状态码": "scene19_unavailable",
            "可清缓存修复": True,
            "说明": "微信页面内部搜索入口不可用（微信可能缓存了旧版视频号脚本，或页面刚更新），关键词搜视频暂时不可用",
        }
    return {"可用": True, "状态码": "ok", "说明": "关键词搜视频可用"}


def cert_paths(runtime=None):
    runtime = runtime or runtime_dir()
    return runtime / "certs" / "channels-local-ca.pem", runtime / "certs" / "channels-local-ca.key"


def backup_file():
    return runtime_dir() / "network-backup.json"


def service_file():
    return runtime_dir() / "service.json"


def port_open(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def windows_tasklist(query):
    """以 CSV 的进程名和 PID 两列为准，排除系统的本地化状态提示。"""
    try:
        result = run_command(
            ["tasklist", "/FI", query, "/FO", "CSV", "/NH"],
            capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return [row for row in csv.reader((result.stdout or "").splitlines()) if len(row) >= 2 and row[1].isdigit()]


def pid_alive(pid):
    if not pid:
        return False
    if not IS_WINDOWS:
        # 下载器是本进程启动的子进程时，退出后要“收尸”，否则一直显示还活着（一键下载程序里出过这个误报）
        try:
            done, _ = os.waitpid(int(pid), os.WNOHANG)
            if done == int(pid):
                return False
        except (ChildProcessError, OSError, ValueError):
            pass
    if IS_WINDOWS:
        rows = windows_tasklist(f"PID eq {int(pid)}")
        return rows is None or any(row[1] == str(int(pid)) for row in rows)
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError):
        return False
    except PermissionError:
        return True


# ---------------- 下载器文件检查 ----------------

def inspect_downloader(path):
    host = host_architecture()
    info = {"本机芯片": host, "下载器格式": "未知", "下载器芯片": [], "匹配": None, "提示": []}
    if not path or not Path(path).is_file():
        info["匹配"] = False
        info["提示"].append("没找到下载器。每种系统和芯片要用对应的版本，不能从别的电脑直接拷")
        return info
    description = ""
    if shutil.which("file"):
        description = run_command(["file", str(path)], text=True, capture_output=True).stdout.lower()
    if "mach-o" in description:
        info["下载器格式"] = "macOS"
    elif "elf" in description:
        info["下载器格式"] = "Linux"
    elif "pe32" in description or "ms windows" in description or (IS_WINDOWS and str(path).lower().endswith(".exe")):
        info["下载器格式"] = "Windows"
    arches = []
    if re.search(r"x86[_-]64|amd64", description):
        arches.append("x86_64")
    if re.search(r"arm64|aarch64", description):
        arches.append("arm64")
    info["下载器芯片"] = sorted(set(arches))
    expected = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}.get(PLATFORM)
    if info["下载器格式"] != "未知" and info["下载器格式"] != expected:
        info["匹配"] = False
        info["提示"].append(f"这台电脑是 {expected}，下载器却是 {info['下载器格式']} 版本")
        return info
    if arches and host not in arches:
        if IS_MACOS and host == "arm64" and arches == ["x86_64"]:
            info["提示"].append("这是 Intel Mac 版本，M 系列芯片 Mac 要靠 Rosetta 才能运行，建议换成 ARM64 版本")
        else:
            info["匹配"] = False
            info["提示"].append(f"下载器是 {arches} 芯片版本，这台电脑是 {host}")
            return info
    info["匹配"] = True if info["下载器格式"] == expected else None
    if not IS_WINDOWS and not os.access(path, os.X_OK):
        info["提示"].append("下载器没有运行权限，需要先执行 chmod +x")
    return info


# ---------------- 证书 ----------------

def cert_trusted():
    cert, _ = cert_paths()
    if not cert.is_file():
        return False
    try:
        if IS_MACOS:
            keychain = Path.home() / "Library/Keychains/login.keychain-db"
            result = run_command(["security", "find-certificate", "-c", CERT_NAME, str(keychain)], capture_output=True)
            return result.returncode == 0
        if IS_WINDOWS:
            der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
            return any(encoding == "x509_asn" and certificate == der
                       for certificate, encoding, _trust in ssl.enum_certificates("ROOT"))
        if IS_LINUX:
            return any(Path(p).is_file() for p in [
                "/usr/local/share/ca-certificates/team-local-channels-ca.crt",
                "/etc/pki/ca-trust/source/anchors/team-local-channels-ca.pem",
            ])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return False


def _load_windows_cert_backend():
    # Keep these libraries outside runtime/python so the running updater can replace them.
    bundled = Path(__file__).resolve().parents[4] / "runtime" / "cert-tools"
    if bundled.is_dir() and str(bundled) not in sys.path:
        sys.path.insert(0, str(bundled))
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa


def can_generate_certificate():
    if shutil.which("openssl"):
        return True
    if not IS_WINDOWS:
        return False
    try:
        _load_windows_cert_backend()
    except (ImportError, OSError):
        return False
    return True


def _generate_cert_with_cryptography(cert, key):
    """没有 openssl 时（Windows）用启动包自带的 cryptography 生成同样的专用证书。"""
    from datetime import datetime, timedelta, timezone

    _load_windows_cert_backend()
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, CERT_NAME),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Team Local Channels Download"),
    ])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(private_key.public_key()), critical=False)
        .sign(private_key, hashes.SHA256())
    )
    key.write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))

def install_certificate():
    use_openssl = bool(shutil.which("openssl"))
    if not IS_WINDOWS and not use_openssl:
        raise UserError("这台电脑没有 openssl，没法生成专用证书。macOS 自带；Windows 可装 Git for Windows 后再试")
    runtime = ensure_runtime()
    cert, key = cert_paths(runtime)
    cert.parent.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        os.chmod(cert.parent, 0o700)
    generated = False
    if not cert.is_file() or not key.is_file():
        cnf_text = (
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_ca\n"
            "prompt = no\n\n"
            "[dn]\n"
            f"CN = {CERT_NAME}\n"
            "O = Team Local Channels Download\n\n"
            "[v3_ca]\n"
            "basicConstraints = critical,CA:TRUE\n"
            "keyUsage = critical,keyCertSign,cRLSign\n"
        )
        try:
            if not use_openssl:
                if not can_generate_certificate():
                    raise UserError("这台电脑缺少生成本机通行证的组件。请回公司下载页重新下载完整启动包。")
                with tempfile.TemporaryDirectory(prefix="wxc-cert-", dir=cert.parent) as temp:
                    staged_cert, staged_key = Path(temp) / cert.name, Path(temp) / key.name
                    _generate_cert_with_cryptography(staged_cert, staged_key)
                    staged_key.replace(key)
                    staged_cert.replace(cert)
            else:
                with tempfile.TemporaryDirectory(prefix="wxc-cert-") as tmp_dir:
                    cnf_path = Path(tmp_dir) / "openssl.cnf"
                    cnf_path.write_text(cnf_text, encoding="utf-8")
                    # 老版本 macOS 自带的 LibreSSL 不支持 -addext，统一改用 -config + -extensions 兼容全平台。
                    run_command([
                        "openssl", "req", "-x509", "-newkey", "rsa:3072", "-sha256", "-days", "3650", "-nodes",
                        "-keyout", str(key), "-out", str(cert),
                        "-config", str(cnf_path), "-extensions", "v3_ca",
                    ], stdin=subprocess.DEVNULL, check=True, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as error:
            raise UserError("生成本机通行证超时，请点「重试」。") from error
        except subprocess.CalledProcessError as error:
            detail = scrub(error.stderr or error.stdout or f"退出码 {error.returncode}")
            raise UserError(f"生成本机通行证失败（{detail}）。") from error
        generated = True
    if not IS_WINDOWS:
        os.chmod(key, 0o600)
    if IS_WINDOWS:
        try:
            run_command(["certutil", "-user", "-addstore", "Root", str(cert)],
                           check=True, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired as error:
            raise UserError(
                "等待 Windows 证书确认超时（2 分钟），本机通行证还没装上。"
                "请点「重试」并在系统弹出安全警告时点「是」。"
            ) from error
        except subprocess.CalledProcessError as error:
            detail = scrub(error.stderr or error.stdout or f"退出码 {error.returncode}")
            raise UserError(
                f"本机通行证没有装进 Windows 受信任证书（{detail}）。"
                "如果刚才系统弹出安全警告，请点「重试」后在系统弹窗里点「是」。"
            ) from error
        where = "Windows 当前用户的受信任根证书"
    elif IS_MACOS:
        keychain = Path.home() / "Library/Keychains/login.keychain-db"
        try:
            run_command(["security", "add-trusted-cert", "-k", str(keychain), str(cert)],
                           check=True, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired as error:
            raise UserError(
                "等待系统密码框确认超时（2 分钟），本机通行证还没装上。"
                "请点「重试」并按 ⌘Tab 切换到钥匙串密码框输入开机密码。"
            ) from error
        except subprocess.CalledProcessError as error:
            raw_detail = (error.stderr or error.stdout or "").strip()
            lowered = raw_detail.lower()
            if (error.returncode == 128 or "-128" in raw_detail
                    or "user canceled" in lowered or "user cancelled" in lowered
                    or "canceled by user" in lowered):
                raise UserError(
                    "你取消了系统密码框，本机通行证还没装上。"
                    "请点「重试」后在弹出的窗口里输入电脑开机密码（看不到弹窗时按 ⌘Tab 切换寻找）。"
                ) from error
            if "user interaction is not allowed" in lowered:
                raise UserError(
                    "当前会话无法弹出系统密码框（或弹窗被切到了后台），本机通行证还没装上。"
                    "请点「重试」，看不到窗口时按 ⌘Tab 找出钥匙串弹窗完成确认。"
                ) from error
            if any(marker in lowered for marker in (
                    "permission denied", "operation not permitted", "not permitted",
                    "authorization", "errsecauthfailed", "errsecnosuchkeychain", "write permissions")):
                raise UserError(
                    f"登录钥匙串权限受限或路径异常（{scrub(raw_detail) or f'退出码 {error.returncode}'}），本机通行证没装上。"
                    "请确认当前系统账号有登录钥匙串写入权限，或按排查手册手动信任证书。"
                ) from error
            raise UserError(
                f"本机通行证没能加入 macOS 登录钥匙串（{scrub(raw_detail) or f'退出码 {error.returncode}'}）。请查看排查手册处理。"
            ) from error
        where = "macOS 登录钥匙串"
    elif IS_LINUX:
        try:
            if shutil.which("update-ca-certificates"):
                target = "/usr/local/share/ca-certificates/team-local-channels-ca.crt"
                run_command(["sudo", "install", "-m", "0644", str(cert), target],
                               check=True, capture_output=True, text=True, timeout=60)
                run_command(["sudo", "update-ca-certificates"],
                               check=True, capture_output=True, text=True, timeout=60)
            elif shutil.which("update-ca-trust"):
                target = "/etc/pki/ca-trust/source/anchors/team-local-channels-ca.pem"
                run_command(["sudo", "install", "-m", "0644", str(cert), target],
                               check=True, capture_output=True, text=True, timeout=60)
                run_command(["sudo", "update-ca-trust"],
                               check=True, capture_output=True, text=True, timeout=60)
            else:
                raise UserError("这台 Linux 没有 update-ca-certificates 或 update-ca-trust，需要手动安装证书")
        except subprocess.TimeoutExpired as error:
            raise UserError("安装系统证书超时，请重试。") from error
        except subprocess.CalledProcessError as error:
            detail = scrub(error.stderr or error.stdout or f"退出码 {error.returncode}")
            raise UserError(f"本机通行证写入系统证书库失败（{detail}）。") from error
        where = "Linux 系统证书库"
    else:
        raise UserError(f"暂不支持 {PLATFORM} 安装证书")
    return {"证书": str(cert), "新生成": generated, "安装到": where, "私钥是否共享": False}


def adopt_legacy(source):
    """沿用旧运行目录里的证书和队列数据库（只复制，不删除旧目录）。"""
    source = Path(source).expanduser().resolve()
    runtime = ensure_runtime()
    copied = []
    old_cert = source / "certs" / "channels-local-ca.pem"
    old_key = source / "certs" / "channels-local-ca.key"
    cert, key = cert_paths(runtime)
    if old_cert.is_file() and old_key.is_file():
        if cert.is_file() or key.is_file():
            raise UserError(f"{runtime} 里已经有证书，没有覆盖。确实要换，请先手动备份并移走 {cert.parent}")
        cert.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old_cert, cert)
        shutil.copy2(old_key, key)
        if not IS_WINDOWS:
            os.chmod(cert.parent, 0o700)
            os.chmod(key, 0o600)
        copied.append("专用证书")
    old_db = source / "data.db"
    db = runtime / "data.db"
    if old_db.is_file():
        if db.is_file():
            raise UserError(f"{db} 已存在，没有覆盖旧队列")
        if port_open(API_PORT):
            raise UserError("下载器正在运行，复制队列数据库前请先停止它")
        shutil.copy2(old_db, db)
        copied.append("下载队列数据库")
    return {"来源": str(source), "复制到": str(runtime), "已复制": copied, "旧目录": "保留未动"}


# ---------------- 配置与启动 ----------------

def write_config(runtime, upstream, max_running=3):
    cert, key = cert_paths(runtime)
    if not cert.is_file() or not key.is_file():
        raise UserError("还没有专用证书，请先运行 `wxc.py env setup --agree`")

    def q(value):
        return json.dumps(str(value), ensure_ascii=False)

    content = f"""api:
  protocol: "http"
  hostname: "127.0.0.1"
  port: {API_PORT}

db:
  type: "sqlite"
  filepath: {q(runtime / "data.db")}

download:
  playDoneAudio: false
  maxRunning: {int(max_running)}

proxy:
  enabled: true
  system: true
  hostname: "127.0.0.1"
  port: {PROXY_PORT}
  skipInstallRootCert: true
  upstreamProxy: {q(upstream)}
  tcpRelay:
    enabled: false
  tun: false

cert:
  file: {q(cert)}
  key: {q(key)}
  name: {q(CERT_NAME)}

inject:
  globalScript: "global.js"

debug:
  error: true
  echolog: false

channels:
  disableLocationToHome: false
  download:
    defaultHighest: false
    frontend: false
    cover: false
    pauseWhenDownload: false
    forceCheckAllFeeds: false
"""
    path = runtime / "config.generated.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def backup_state():
    return read_json(backup_file(), None)


def _save_backup(snap):
    atomic_write_json(backup_file(), {
        "状态": "待恢复",
        "备份时间": now().isoformat(),
        "备份时已指向采集代理": network.points_to_us(snap),
        "设置": snap,
    })


def restore_network():
    """按备份恢复上网设置并核对。没有待恢复的备份时如实说明。"""
    state = backup_state()
    if not state or state.get("状态") != "待恢复":
        current = network.snapshot()
        result = {"需要恢复": False, "说明": "没有待恢复的备份", "当前设置": network.describe(current)}
        if network.points_to_us(current) and port_open(PROXY_PORT):
            result["手动处理"] = "请先确认下载器已退出，再核对上网设置"
        elif network.points_to_us(current):
            network.turn_off_ours(current)
            after = network.snapshot()
            ok = not network.points_to_us(after)
            result["额外处理"] = "发现系统代理仍指向已关闭的采集代理，" + ("已把这几项关掉并核对过" if ok else "尝试关掉但没成功，请手动处理")
            result["当前设置"] = network.describe(after)
            if not ok:
                result["手动处理"] = manual_restore_hint()
        return result
    saved = state["设置"]
    if state.get("备份时已指向采集代理"):
        # 备份本身就是采集代理（上次没恢复干净时留下的），恢复它等于断网，改为关掉指向采集代理的项。
        network.restore(saved)
        network.turn_off_ours(network.snapshot())
        after = network.snapshot()
        verified = not network.points_to_us(after)
    else:
        network.restore(saved)
        after = network.snapshot()
        verified = network.same(saved, after) and not network.points_to_us(after)
    if verified:
        state["状态"] = "已恢复"
        state["恢复时间"] = now().isoformat()
        atomic_write_json(backup_file(), state)
    return {
        "需要恢复": True,
        "已恢复并核对一致": verified,
        "恢复后设置": network.describe(after),
        "原来的设置": network.describe(saved),
    }


def _old_backup_recovery_error(reason, detail=""):
    hint = manual_restore_hint()
    detail_text = f"（{scrub(detail)}）" if detail else ""
    msg = f"旧备份恢复未核对：{reason}{detail_text}。请先按提示手动恢复：{hint}；然后再运行 `wxc.py env restore-network` 核对"
    return StructuredUserError(
        msg,
        {
            "状态码": "recovery_failed",
            "原因": f"旧备份恢复未核对：{reason}{detail_text}",
            "建议操作": f"请先按提示手动恢复：{hint}；然后再运行恢复核对。",
            "恢复状态": "旧备份恢复未核对",
            "手动处理": hint,
        },
    )


def start(upstream="", max_running=3, *, owner_pid=None, checkpoint=None, on_backup=None):
    """启动或复用下载器。返回结果字典。调用前必须已取得用户同意（修改上网设置）。"""
    runtime = ensure_runtime()
    api = Api(timeout=2) if checkpoint else Api()
    if api.alive():
        info = read_json(service_file(), {}) or {}
        return {
            "启动": False,
            "复用": True,
            "说明": "下载器已经在运行，直接复用，没有启动第二个",
            "由本工具启动": _is_ours(info),
        }
    if port_open(API_PORT) or port_open(PROXY_PORT):
        raise UserError("2022 或 2023 端口被别的程序占着，但不是能用的下载器。请先关掉占用的程序再试")
    downloader, _ = find_tool("downloader")
    check = inspect_downloader(downloader)
    if check["匹配"] is False:
        raise UserError("；".join(check["提示"]))
    state = backup_state()
    notes = list(check["提示"])
    if state and state.get("状态") == "待恢复":
        # 上次没恢复：先恢复。恢复没核对通过或系统命令报错就停下，保留原备份，绝不用半恢复的状态覆盖它。
        try:
            result = restore_network()
        except (UserError, OSError) as error:
            raise _old_backup_recovery_error(
                "上次改过的上网设置恢复时系统命令报错，可能只恢复了一部分，为了不弄丢原来的设置，这次没有启动",
                str(error),
            ) from error
        if not result.get("已恢复并核对一致"):
            raise _old_backup_recovery_error(
                "上次改过的上网设置没能恢复原样，为了不弄丢原来的设置，这次没有启动",
            )
        notes.append("上次的上网设置没恢复，已先恢复并核对一致")
    current = network.snapshot()
    if network.points_to_us(current):
        try:
            network.turn_off_ours(current)
            current = network.snapshot()
        except (UserError, OSError) as error:
            raise _old_backup_recovery_error(
                "尝试关闭指向已退出采集代理的系统设置时出错，可能只改了一部分，这次没有启动",
                str(error),
            ) from error
        if network.points_to_us(current):
            raise _old_backup_recovery_error(
                "系统代理还指向已关闭的采集代理，关不掉，没有启动",
            )
        notes.append("系统代理还指向已关闭的采集代理，已先关掉")
    _save_backup(current)
    if on_backup:
        on_backup()
    process = None
    try:
        if checkpoint:
            checkpoint()
        config = write_config(runtime, upstream, max_running)
        log = (runtime / "downloader.log").open("a", encoding="utf-8")
        options = {"stdout": log, "stderr": subprocess.STDOUT, "cwd": str(runtime)}
        if IS_WINDOWS:
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        try:
            process = subprocess.Popen([str(downloader), "--workdir", str(runtime), "-c", str(config)],
                                       **windows_process_options(options))
        finally:
            log.close()
        atomic_write_json(service_file(), {"pid": process.pid, "启动时间": now().isoformat(), "下载器": str(downloader)})
        watcher = _start_watcher(process.pid, owner_pid) if owner_pid else None
        if owner_pid and not watcher:
            raise UserError("自动恢复程序没有启动，本次连接已结束")
        deadline = time.time() + 40
        while time.time() < deadline:
            if checkpoint:
                checkpoint()
            if process.poll() is not None:
                raise UserError(f"下载器启动后马上退出了（退出码 {process.returncode}），详情见 {runtime / 'downloader.log'}")
            if api.alive():
                if IS_LINUX:
                    network.set_linux_local_proxy()
                if not owner_pid:
                    watcher = _start_watcher(process.pid)
                return {
                    "启动": True,
                    "复用": False,
                    "pid": process.pid,
                    "原来的上网设置": network.describe(current),
                    "下载器意外退出时自动恢复网络": watcher,
                    "提示": notes,
                }
            time.sleep(0.5)
        raise UserError("下载器 40 秒内没有就绪")
    except BaseException:
        exited = process is None or _terminate(process.pid)
        if exited or not owner_pid:
            restore_network()
        raise


def _start_watcher(pid, owner_pid=None):
    """后台起一个小看门程序：下载器意外退出（崩溃、被关、电脑没走 env stop）时自动恢复上网设置。"""
    script = Path(__file__).resolve().parent.parent / "wxc.py"
    options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if IS_WINDOWS:
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    command = [sys.executable, str(script), "env", "watch", "--pid", str(pid)]
    if owner_pid:
        command += ["--owner-pid", str(owner_pid)]
    try:
        subprocess.Popen(command, **windows_process_options(options))
        return True
    except OSError:
        return False


def watch(pid, interval=5, owner_pid=None):
    """等下载器进程结束；结束时上网设置还没恢复就恢复。由 start 自动启动，不需要手动调用。"""
    while pid_alive(pid) and (not owner_pid or pid_alive(owner_pid)):
        time.sleep(interval)
    with runtime_lock(wait=True):
        # 旧看门程序不能恢复已经由另一轮接管的备份。
        info = read_json(service_file(), {}) or {}
        if info.get("pid") == pid and (backup_state() or {}).get("状态") == "待恢复":
            if owner_pid:
                return stop_verified()
            if not pid_alive(pid):
                return restore_network()
    return {"需要恢复": False}


def _is_ours(info):
    """服务记录里的进程是否还是那个下载器（防止进程号被系统分给了别的程序）。"""
    pid = info.get("pid")
    if not pid:
        return False
    name = str(info.get("下载器") or "wx_video_download").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if IS_WINDOWS:
        rows = windows_tasklist(f"PID eq {int(pid)}")
        return rows is not None and any(
            row[1] == str(int(pid)) and row[0].lower().removesuffix(".exe") == name.removesuffix(".exe")
            for row in rows
        )
    if not pid_alive(pid):
        return False
    try:
        output = run_command(["ps", "-p", str(int(pid)), "-o", "comm="], text=True, capture_output=True).stdout
    except OSError:
        return True
    return name.split(".")[0][:15] in output.lower()


def _terminate(pid):
    if not pid or not pid_alive(pid):
        return True
    try:
        if IS_WINDOWS:
            run_command(["taskkill", "/PID", str(pid), "/T"], capture_output=True)
        else:
            os.killpg(int(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except (ProcessLookupError, OSError):
            pass
    for _ in range(20):
        if not pid_alive(pid):
            return True
        time.sleep(0.5)
    try:
        if IS_WINDOWS:
            run_command(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(int(pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    time.sleep(1)
    return not pid_alive(pid)


def stop(force=False, *, wait_for_exit=False):
    """停止本工具启动的下载器，恢复并核对上网设置。"""
    info = read_json(service_file(), {}) or {}
    pid = info.get("pid")
    result = {}
    running = port_open(API_PORT) or port_open(PROXY_PORT)
    ours = False
    try:
        ours = _is_ours(info)
        stopped = _terminate(pid) if ours else not running
    except (OSError, ValueError, subprocess.SubprocessError):
        stopped = False
    pending = IS_WINDOWS and (backup_state() or {}).get("状态") == "待恢复"
    if ours:
        result["进程已退出"] = stopped
    elif running and not force and not pending:
        result["进程已退出"] = False
        result["说明"] = "下载器在运行，但不是本工具启动的，没有关闭它，也没有改动上网设置。确认要关时请手动退出它，再运行 `wxc.py env stop`"
        result["全部正常"] = False
        return result
    else:
        result["进程已退出"] = stopped if IS_WINDOWS else True
    for _ in range(10):
        if not (port_open(API_PORT) or port_open(PROXY_PORT)):
            break
        time.sleep(0.5)
    result["2022端口已关闭"] = not port_open(API_PORT)
    result["2023端口已关闭"] = not port_open(PROXY_PORT)
    if wait_for_exit and not pending and not all(result[name] for name in ("进程已退出", "2022端口已关闭", "2023端口已关闭")):
        result["全部正常"] = False
        result["手动处理"] = manual_restore_hint()
        return result
    network_result = restore_network()
    result["上网设置"] = network_result
    if result["进程已退出"]:
        try:
            service_file().unlink()
        except OSError:
            pass
    ok_network = (
        network_result.get("已恢复并核对一致") is True if network_result.get("需要恢复")
        else not network_result.get("手动处理")
    )
    result["上网设置已核对"] = ok_network
    result["全部正常"] = bool(result["进程已退出"] and result["2022端口已关闭"] and result["2023端口已关闭"] and ok_network)
    if not result["全部正常"]:
        result["手动处理"] = (
            "已核对上网设置，下载器或端口还没关闭。请退出下载器后再试"
            if ok_network else manual_restore_hint()
        )
    return result


def stop_verified():
    """用于工作台的收尾。下载器完全退出后核对，失败时等一秒再重试。"""
    result = {"全部正常": False, "手动处理": manual_restore_hint()}
    verified = None
    for attempt in range(2):
        try:
            result = stop(wait_for_exit=True)
            if result.get("全部正常") and not result.get("上网设置", {}).get("手动处理"):
                return result
            if result.get("上网设置已核对"):
                verified = result
            elif result.get("上网设置已核对") is False:
                verified = None
        except Exception:
            # 即使系统检查命令暂时失败，也给恢复一次重试机会。
            pass
        if attempt == 0:
            time.sleep(1)
    result = verified or result
    result.setdefault("手动处理", result.get("说明") or manual_restore_hint())
    return result


def manual_restore_hint():
    if IS_MACOS:
        return "打开 系统设置 → 网络 → 当前网络 → 详细信息 → 代理，把指向 127.0.0.1:2023 的项关掉"
    if IS_WINDOWS:
        return "打开 设置 → 网络和 Internet → 代理，关闭“使用代理服务器”"
    return "打开 设置 → 网络 → 网络代理，改回“禁用”或原来的设置"


def status():
    api = Api(timeout=5)
    alive = api.alive()
    info = read_json(service_file(), {}) or {}
    state = backup_state() or {}
    if not alive and state.get("状态") == "待恢复" and not port_open(PROXY_PORT):
        # 下载器已经不在了但网络没恢复（比如意外退出），顺手恢复
        restore_network()
        state = backup_state() or {}
    connected = api.channels_connected() if alive else False
    script_info = inspect_global_script()
    probe = _probe_keyword_search(api, script_info, alive, connected)
    result = {
        "下载器在运行": alive,
        "视频号页面已连上": connected,
        "由本工具启动": _is_ours(info),
        "上网设置备份": state.get("状态") or "没有",
        "运行目录": str(runtime_dir()),
        "关键词搜索脚本": script_info,
        "关键词搜视频可用": probe["可用"],
        "关键词搜视频状态": probe["状态码"],
        "关键词搜视频说明": probe["说明"],
    }
    try:
        result["当前上网设置"] = network.describe(network.snapshot())
    except UserError as error:
        result["当前上网设置"] = [str(error)]
    return result


def check(*, offline=False):
    """只读预检：不安装、不修改、不启动。"""
    downloader, source = find_tool("downloader")
    api = None if offline else Api(timeout=5)
    alive = api.alive() if api else False
    connected = api.channels_connected() if alive else False
    script_info = inspect_global_script()
    probe = _probe_keyword_search(api, script_info, alive, connected)
    result = {
        "系统": PLATFORM,
        "芯片": host_architecture(),
        "实测过": IS_MACOS and host_architecture() == "x86_64",
        "运行目录": str(runtime_dir()),
        "下载器": {"路径": str(downloader) if downloader else "", "来源": source, **inspect_downloader(downloader)},
        "openssl": bool(shutil.which("openssl")),
        "可生成专用证书": can_generate_certificate(),
        "专用证书已生成": cert_paths()[0].is_file(),
        "专用证书已信任": cert_trusted(),
        "下载器在运行": alive,
        "上网设置备份": (backup_state() or {}).get("状态") or "没有",
        "旧版运行目录": legacy_runtimes(),
        "关键词搜索脚本": script_info,
        "关键词搜视频可用": probe["可用"],
        "关键词搜视频状态": probe["状态码"],
        "关键词搜视频说明": probe["说明"],
    }
    try:
        snap = network.snapshot()
        result["当前上网设置"] = network.describe(snap)
        result["当前已指向采集代理"] = network.points_to_us(snap)
    except UserError as error:
        result["当前上网设置"] = [str(error)]
    try:
        import openpyxl  # noqa: F401
        result["Excel组件"] = True
    except ImportError:
        result["Excel组件"] = False
    result["实测说明"] = "这台电脑的系统和芯片已实测过" if result["实测过"] else "这类电脑还没实测过，第一次请先小批量试"
    return result
