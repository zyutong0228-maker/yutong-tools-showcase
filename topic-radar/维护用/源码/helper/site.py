#!/usr/bin/env python3
"""公司 Mac 的启动包与工具分发下载页。"""

import argparse
import getpass
import hashlib
import hmac
import io
import json
import os
import plistlib
import posixpath
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from html import escape
from http.server import ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlsplit

import team
import updater
from http_files import FileHandler
from team_site import TeamRequestMixin
from settings import (ASSETS, BUNDLED_PYTHON_VERSION, COMMON, FFMPEG_ASSETS, GUIDE_FILE, GUIDE_ROUTE, HERE, LOOPBACK,
                      PLATFORM_ASR_WHEELS, PREBUNDLED_WHEELS, PYTHON_ASSETS, PYTHON_BASE_URL, ROOT, WINDOWS_CERT_WHEELS,
                      TEAM_PAGE_FILE, TEAM_QRCODE_FILE, asset_cache_dir, display_version, latest_release,
                      load_config, origin)

sys.path.insert(0, str(COMMON))
from wxc import service, setup_tools  # noqa: E402
from wxc.system_command import run_command  # noqa: E402

LABEL = "com.wxc.workbench.site"
VISUAL_GUIDE_FILE = ROOT / "维护用" / "文档" / "首次使用图示指南.html"
VISUAL_GUIDE_ROUTE = "/first-use-guide.html"
PACKAGE_PLATFORMS = {
    "mac-arm64": ("Mac · Apple 芯片", "启动工作台助手.command", ""),
    "mac-x86_64": ("Mac · Intel 芯片", "启动工作台助手.command", ""),
    "windows": ("Windows", "启动工作台助手.bat", "未实测"),
}
DOWNLOADER_PLATFORM_KEYS = {
    "mac-arm64": ("macos", "arm64"),
    "mac-x86_64": ("macos", "x86_64"),
    "windows": ("windows", "x86_64"),
}


def add_to_package(archive, name, data, mode=0o644):
    # 固定压缩条目的时间与权限，内容相同时校验值保持一致。
    item = zipfile.ZipInfo(name)
    item.create_system = 3
    item.external_attr = (stat.S_IFREG | mode) << 16
    archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)


def add_symlink_to_package(archive, name, target):
    item = zipfile.ZipInfo(name)
    item.create_system = 3
    item.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive.writestr(item, target.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)


def _safe_tar_member_path(raw_name):
    cleaned = posixpath.normpath(raw_name.replace("\\", "/")).lstrip("/")
    if not cleaned or cleaned == "." or cleaned.startswith("..") or "/../" in f"/{cleaned}/":
        return None
    return cleaned


def platform_readiness_detail(platform, cache_dir, *, verify_checksum=True):
    """检查指定平台启动包所需的 Python、导表组件、转文字引擎、FFmpeg、语音模型与下载器缓存是否齐备且指纹一致。"""
    root = Path(cache_dir)
    missing = []
    py_name, py_sha, _ = PYTHON_ASSETS[platform]
    py_path = root / "python" / py_name
    if not py_path.is_file():
        missing.append("独立 Python")
    elif verify_checksum and setup_tools.sha256(py_path) != py_sha:
        missing.append("独立 Python（指纹不对）")

    wheels_ok = True
    for whl_name, _, whl_sha in PREBUNDLED_WHEELS:
        whl_path = root / "wheels" / whl_name
        if not whl_path.is_file():
            wheels_ok = False
        elif verify_checksum and setup_tools.sha256(whl_path) != whl_sha:
            wheels_ok = False
    if not wheels_ok:
        missing.append("导表组件")

    asr_wheels_ok = True
    for whl_name, _, whl_sha in PLATFORM_ASR_WHEELS[platform]:
        whl_path = root / "wheels" / whl_name
        if not whl_path.is_file():
            asr_wheels_ok = False
        elif verify_checksum and setup_tools.sha256(whl_path) != whl_sha:
            asr_wheels_ok = False
    if not asr_wheels_ok:
        missing.append("转文字引擎（sherpa-onnx / numpy）")

    if platform == "windows":
        for name, _, digest in WINDOWS_CERT_WHEELS:
            wheel = root / "wheels" / name
            if not wheel.is_file() or (verify_checksum and setup_tools.sha256(wheel) != digest):
                missing.append("Windows 专用证书组件")
                break

    ff_name, _, ff_sha = FFMPEG_ASSETS[platform]
    ff_path = root / "ffmpeg" / ff_name
    if not ff_path.is_file():
        missing.append("FFmpeg")
    elif verify_checksum and setup_tools.sha256(ff_path) != ff_sha:
        missing.append("FFmpeg（指纹不对）")

    asr_model_dir = root / "asr" / setup_tools.SENSEVOICE_MODEL_NAME
    model_ok = True
    for fname, expected_sha in setup_tools.SENSEVOICE_FILES.items():
        fpath = asr_model_dir / fname
        if not fpath.is_file():
            model_ok = False
        elif verify_checksum and setup_tools.sha256(fpath) != expected_sha:
            model_ok = False
    vad_name, vad_sha = setup_tools.VAD_FILE
    vad_path = root / "asr" / vad_name
    if not vad_path.is_file() or (verify_checksum and setup_tools.sha256(vad_path) != vad_sha):
        model_ok = False
    if not model_ok:
        missing.append("SenseVoice 语音模型")

    dl_key = DOWNLOADER_PLATFORM_KEYS[platform]
    dl_name, dl_sha = setup_tools.DOWNLOADER_ASSETS[dl_key]
    dl_path = root / "downloader" / dl_name
    if not dl_path.is_file():
        missing.append("视频号下载器")
    elif verify_checksum and setup_tools.sha256(dl_path) != dl_sha:
        missing.append("视频号下载器（指纹不对）")

    return {"ready": not missing, "missing": missing}


def _unpack_wheel_to_archive(archive, whl_path, dest_prefix):
    with zipfile.ZipFile(whl_path, "r") as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            rel = _safe_tar_member_path(info.filename)
            if not rel:
                continue
            raw_mode = (info.external_attr >> 16) & 0o777
            is_exec = bool(raw_mode & 0o111) or rel.endswith((".so", ".dylib", ".dll", ".pyd"))
            mode = 0o755 if is_exec else 0o644
            add_to_package(archive, f"{dest_prefix}/{rel}", zf.read(info.filename), mode)


def _extract_ffmpeg_from_wheel(whl_path):
    """从 imageio-ffmpeg wheel 提取独立 ffmpeg 二进制字节流。"""
    with zipfile.ZipFile(whl_path, "r") as zf:
        candidates = [
            info for info in sorted(zf.infolist(), key=lambda i: i.filename)
            if not info.is_dir()
            and "imageio_ffmpeg/binaries/" in info.filename.replace("\\", "/")
            and Path(info.filename).name.lower().startswith("ffmpeg")
        ]
        if not candidates:
            raise RuntimeError(f"在 {Path(whl_path).name} 中找不到 ffmpeg 程序文件")
        return zf.read(candidates[0].filename)


def _add_bundled_python(archive, top, platform, cache_dir, *, verify_checksum=True):
    py_name, py_sha, site_rel = PYTHON_ASSETS[platform]
    py_path = Path(cache_dir) / "python" / py_name
    if not py_path.is_file():
        return False, False
    if verify_checksum and setup_tools.sha256(py_path) != py_sha:
        return False, False

    extracted_files = {}
    with tarfile.open(py_path, "r:*") as tf:
        members = sorted(tf.getmembers(), key=lambda m: m.name)
        link_targets = {}
        for member in members:
            rel = _safe_tar_member_path(member.name)
            if not rel:
                continue
            if member.isfile():
                handle = tf.extractfile(member)
                data = handle.read() if handle else b""
                extracted_files[rel] = (data, member.mode & 0o777)
                add_to_package(archive, f"{top}/runtime/{rel}", data, mode=(member.mode & 0o777) or 0o644)
            elif member.issym():
                target = member.linkname
                if not target or target.startswith("/") or "\\" in target:
                    continue
                resolved_link = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
                if resolved_link == ".." or resolved_link.startswith("../"):
                    continue
                add_symlink_to_package(archive, f"{top}/runtime/{rel}", target)
            elif member.islnk():
                target_rel = _safe_tar_member_path(member.linkname)
                if target_rel:
                    link_targets[rel] = target_rel
        for rel, target_rel in sorted(link_targets.items()):
            if target_rel in extracted_files:
                data, mode = extracted_files[target_rel]
                add_to_package(archive, f"{top}/runtime/{rel}", data, mode=mode or 0o644)

    site_prefix = f"{top}/runtime/python/{site_rel}"
    wheels_ok = True
    for whl_name, _, whl_sha in PREBUNDLED_WHEELS:
        whl_path = Path(cache_dir) / "wheels" / whl_name
        if not whl_path.is_file():
            wheels_ok = False
            continue
        if verify_checksum and setup_tools.sha256(whl_path) != whl_sha:
            wheels_ok = False
            continue
        _unpack_wheel_to_archive(archive, whl_path, site_prefix)

    asr_wheels_ok = True
    for whl_name, _, whl_sha in PLATFORM_ASR_WHEELS[platform]:
        whl_path = Path(cache_dir) / "wheels" / whl_name
        if not whl_path.is_file() or (verify_checksum and setup_tools.sha256(whl_path) != whl_sha):
            asr_wheels_ok = False
            continue
        _unpack_wheel_to_archive(archive, whl_path, site_prefix)

    ff_name, _, ff_sha = FFMPEG_ASSETS[platform]
    ff_path = Path(cache_dir) / "ffmpeg" / ff_name
    ffmpeg_ok = False
    ffmpeg_sha = ""
    ff_bin_name = "ffmpeg.exe" if platform == "windows" else "ffmpeg"
    if ff_path.is_file() and (not verify_checksum or setup_tools.sha256(ff_path) == ff_sha):
        ff_bytes = _extract_ffmpeg_from_wheel(ff_path)
        ffmpeg_sha = hashlib.sha256(ff_bytes).hexdigest()
        add_to_package(archive, f"{top}/runtime/bin/{ff_bin_name}", ff_bytes, 0o755)
        ffmpeg_ok = True

    asr_root = Path(cache_dir) / "asr"
    model_dir = asr_root / setup_tools.SENSEVOICE_MODEL_NAME
    vad_name, vad_sha = setup_tools.VAD_FILE
    vad_path = asr_root / vad_name
    models_ok = True
    model_hashes = {}
    for fname, expected_sha in setup_tools.SENSEVOICE_FILES.items():
        fpath = model_dir / fname
        if not fpath.is_file():
            models_ok = False
            continue
        data = fpath.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if verify_checksum and digest != expected_sha:
            models_ok = False
            continue
        model_hashes[fname] = digest
        add_to_package(archive, f"{top}/runtime/asr-models/{setup_tools.SENSEVOICE_MODEL_NAME}/{fname}", data, 0o644)
    vad_digest = ""
    if vad_path.is_file():
        vad_bytes = vad_path.read_bytes()
        vad_digest = hashlib.sha256(vad_bytes).hexdigest()
        if verify_checksum and vad_digest != vad_sha:
            models_ok = False
        else:
            add_to_package(archive, f"{top}/runtime/asr-models/{vad_name}", vad_bytes, 0o644)
    else:
        models_ok = False

    if ffmpeg_ok or models_ok:
        manifest_payload = {
            "platform": platform,
            "ffmpeg": f"bin/{ff_bin_name}" if ffmpeg_ok else "",
            "ffmpeg_sha256": ffmpeg_sha,
            "sensevoice_model": setup_tools.SENSEVOICE_MODEL_NAME,
            "sensevoice_files": model_hashes,
            "vad_file": vad_name,
            "vad_sha256": vad_digest,
        }
        add_to_package(
            archive,
            f"{top}/runtime/asr-manifest.json",
            json.dumps(manifest_payload, ensure_ascii=False, indent=2).encode("utf-8"),
            0o644,
        )

    return True, (wheels_ok and asr_wheels_ok and ffmpeg_ok and models_ok)


def _host_package_platform():
    plat_key = setup_tools.platform_key()
    return {"macos arm64": "mac-arm64", "macos x86_64": "mac-x86_64", "windows x86_64": "windows"}.get(
        f"{plat_key[0]} {plat_key[1]}"
    )


def verify_extracted_python(pkg_bytes, platform):
    """解压启动包内自带 Python（含符号链接）并实测 import ssl, openpyxl。"""
    top = f"视频号选题工作台助手-{platform}"
    with tempfile.TemporaryDirectory(prefix="wxc-py-verify-") as temp_dir:
        root = Path(temp_dir)
        with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zf:
            has_asr = f"{top}/runtime/asr-manifest.json" in zf.namelist()
            for info in zf.infolist():
                if not info.filename.startswith((f"{top}/runtime/python/", f"{top}/runtime/cert-tools/")):
                    continue
                rel = _safe_tar_member_path(info.filename)
                if not rel:
                    continue
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                mode = (info.external_attr >> 16) & 0o170777
                if stat.S_ISLNK(mode):
                    target = zf.read(info.filename).decode("utf-8")
                    if not target or target.startswith("/") or "\\" in target:
                        raise RuntimeError(f"{platform} 启动包包含非法符号链接：{rel}")
                    resolved_link = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
                    if resolved_link == ".." or resolved_link.startswith("../"):
                        raise RuntimeError(f"{platform} 启动包符号链接越界：{rel}")
                    if dest.exists() or dest.is_symlink():
                        dest.unlink()
                    os.symlink(target, dest)
                else:
                    dest.write_bytes(zf.read(info.filename))
                    if mode & 0o111:
                        dest.chmod((mode & 0o777) or 0o755)
        py_base = root / top / "runtime" / "python"
        candidates = (
            [py_base / "python.exe"]
            if platform == "windows"
            else [py_base / "bin" / "python3.12", py_base / "bin" / "python3"]
        )
        exe = next((p for p in candidates if p.is_file()), None)
        if not exe:
            raise RuntimeError(f"{platform} 启动包未找到可执行 Python 入口")
        check_expr = "import ssl, openpyxl, sherpa_onnx, numpy" if has_asr else "import ssl, openpyxl"
        if platform == "windows" and (py_base.parent / "cert-tools").is_dir():
            check_expr += "; import sys; sys.path.insert(0, sys.argv[1]); from cryptography.hazmat.primitives.asymmetric import rsa"
        args = [str(exe), "-c", check_expr, str(py_base.parent / "cert-tools")]
        res = run_command(args, capture_output=True, text=True, timeout=20)
        if res.returncode != 0:
            raise RuntimeError(f"{platform} 自带 Python 自检失败：{res.stderr.strip() or res.stdout.strip()}")


def prepare_assets(cache_dir=None, platforms=None):
    """在公司维护机上预先拉齐自带 Python、导表与转文字组件、FFmpeg、SenseVoice 模型和各系统下载器（核对 SHA-256 并自检本机包）。"""
    root = Path(cache_dir) if cache_dir is not None else asset_cache_dir()
    (root / "python").mkdir(parents=True, exist_ok=True)
    (root / "wheels").mkdir(parents=True, exist_ok=True)
    (root / "ffmpeg").mkdir(parents=True, exist_ok=True)
    (root / "asr").mkdir(parents=True, exist_ok=True)
    (root / "downloader").mkdir(parents=True, exist_ok=True)

    selected = list(platforms or PACKAGE_PLATFORMS.keys())
    summary = {
        "cache_dir": str(root), "python": {}, "wheels": {}, "asr_wheels": {},
        "ffmpeg": {}, "asr_models": {}, "downloader": {}, "self_check": {},
    }

    for plat in selected:
        py_name, py_sha, _ = PYTHON_ASSETS[plat]
        target = root / "python" / py_name
        if target.is_file() and setup_tools.sha256(target) == py_sha:
            summary["python"][plat] = "已有"
        else:
            setup_tools.fetch(PYTHON_BASE_URL + py_name, target, py_sha, f"自带 Python（{plat}）")
            summary["python"][plat] = "已下载"

    for whl_name, whl_url, whl_sha in PREBUNDLED_WHEELS:
        target = root / "wheels" / whl_name
        if target.is_file() and setup_tools.sha256(target) == whl_sha:
            summary["wheels"][whl_name] = "已有"
        else:
            setup_tools.fetch(whl_url, target, whl_sha, whl_name)
            summary["wheels"][whl_name] = "已下载"

    for plat in selected:
        for whl_name, whl_url, whl_sha in PLATFORM_ASR_WHEELS[plat]:
            target = root / "wheels" / whl_name
            if target.is_file() and setup_tools.sha256(target) == whl_sha:
                summary["asr_wheels"][whl_name] = "已有"
            else:
                setup_tools.fetch(whl_url, target, whl_sha, whl_name)
                summary["asr_wheels"][whl_name] = "已下载"

    if "windows" in selected:
        for name, url, digest in WINDOWS_CERT_WHEELS:
            target = root / "wheels" / name
            if target.is_file() and setup_tools.sha256(target) == digest:
                summary["wheels"][name] = "已有"
            else:
                setup_tools.fetch(url, target, digest, name)
                summary["wheels"][name] = "已下载"

    for plat in selected:
        ff_name, ff_url, ff_sha = FFMPEG_ASSETS[plat]
        target = root / "ffmpeg" / ff_name
        if target.is_file() and setup_tools.sha256(target) == ff_sha:
            summary["ffmpeg"][plat] = "已有"
        else:
            setup_tools.fetch(ff_url, target, ff_sha, f"FFmpeg（{plat}）")
            summary["ffmpeg"][plat] = "已下载"

    asr_dir = root / "asr"
    model_dir = asr_dir / setup_tools.SENSEVOICE_MODEL_NAME
    model_ready = all(
        (model_dir / fname).is_file() and setup_tools.sha256(model_dir / fname) == fsha
        for fname, fsha in setup_tools.SENSEVOICE_FILES.items()
    )
    archive_path = asr_dir / setup_tools.SENSEVOICE_ARCHIVE
    if model_ready and archive_path.is_file() and setup_tools.sha256(archive_path) == setup_tools.SENSEVOICE_ARCHIVE_SHA256:
        summary["asr_models"][setup_tools.SENSEVOICE_MODEL_NAME] = "已有"
    else:
        setup_tools.fetch(
            setup_tools._ASR_RELEASE + setup_tools.SENSEVOICE_ARCHIVE,
            archive_path, setup_tools.SENSEVOICE_ARCHIVE_SHA256, "SenseVoice 语音模型（约 160MB）",
        )
        if model_dir.exists():
            shutil.rmtree(model_dir)
        setup_tools._extract(archive_path, asr_dir)
        for fname, fsha in setup_tools.SENSEVOICE_FILES.items():
            if not (model_dir / fname).is_file() or setup_tools.sha256(model_dir / fname) != fsha:
                shutil.rmtree(model_dir, ignore_errors=True)
                archive_path.unlink(missing_ok=True)
                raise RuntimeError(f"SenseVoice 模型文件 {fname} 指纹对不上，已丢弃")
        summary["asr_models"][setup_tools.SENSEVOICE_MODEL_NAME] = "已下载"

    vad_name, vad_sha = setup_tools.VAD_FILE
    vad_path = asr_dir / vad_name
    if vad_path.is_file() and setup_tools.sha256(vad_path) == vad_sha:
        summary["asr_models"][vad_name] = "已有"
    else:
        setup_tools.fetch(setup_tools._ASR_RELEASE + vad_name, vad_path, vad_sha, "切分语音小模型")
        summary["asr_models"][vad_name] = "已下载"

    for plat in selected:
        dl_key = DOWNLOADER_PLATFORM_KEYS[plat]
        dl_name, dl_sha = setup_tools.DOWNLOADER_ASSETS[dl_key]
        target = root / "downloader" / dl_name
        if target.is_file() and setup_tools.sha256(target) == dl_sha:
            summary["downloader"][dl_name] = "已有"
        else:
            setup_tools.fetch(setup_tools._RELEASE + dl_name, target, dl_sha, f"下载器（{plat}）")
            summary["downloader"][dl_name] = "已下载"

    host_plat = _host_package_platform()
    if host_plat in selected:
        pkg_bytes = package(load_config(), host_plat, cache_dir=root, verify_checksum=True, require_bundled=True)
        verify_extracted_python(pkg_bytes, host_plat)
        summary["self_check"][host_plat] = "import ssl, openpyxl, sherpa_onnx, numpy 通过"

    return summary


def package(config, platform, *, asset_base_url="", cache_dir=None, verify_checksum=True, require_bundled=False,
            built_at=""):
    content = io.BytesIO()
    _, launcher, _ = PACKAGE_PLATFORMS[platform]
    resolved_cache = Path(cache_dir) if cache_dir is not None else asset_cache_dir()
    if require_bundled:
        detail = platform_readiness_detail(platform, resolved_cache, verify_checksum=verify_checksum)
        if not detail["ready"]:
            raise RuntimeError(f"{platform} 分发缓存不完整，缺少：{', '.join(detail['missing'])}")
    files = {
        *ASSETS.values(),
        ROOT / "更新说明.md",
        *(HERE / name for name in (
            "server.py", "workbench.py", "settings.py", "http_files.py",
            "account_lock.py", "storage.py", "tasks.py", "team.py", "polish.py", "doc_export.py", "updater.py",
        )),
        *(HERE / "prompts").glob("*.md"),
        COMMON / "wxc.py", *(COMMON / "wxc").glob("*.py"),
        COMMON / "wxc" / "inject" / "global.js",
    }
    if VISUAL_GUIDE_FILE.is_file():
        files.add(VISUAL_GUIDE_FILE)
    # 网页服务无需随启动包分发。公司硬盘上的工具、运行目录、证书和用户文件不在清单里。
    top = f"视频号选题工作台助手-{platform}"
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:
        entry = (ROOT / launcher).read_bytes()
        if platform == "windows":
            entry = entry.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        add_to_package(archive, f"{top}/{launcher}", entry, 0o644 if platform == "windows" else 0o755)
        reset_script = ROOT / "工作台修复-重置运行状态.command"
        if platform != "windows" and reset_script.is_file():
            add_to_package(archive, f"{top}/{reset_script.name}", reset_script.read_bytes(), 0o755)
        add_to_package(archive, f"{top}/{GUIDE_FILE.relative_to(ROOT).as_posix()}", GUIDE_FILE.read_bytes())
        add_to_package(archive, f"{top}/runtime/platform.txt", f"{platform}\n".encode("utf-8"), 0o644)
        build_info = {
            "版本": config["package_version"],
            "目标平台": platform,
            "构建机芯片": service.host_architecture(),
        }
        if built_at:
            build_info["打包时间"] = built_at
        add_to_package(archive, f"{top}/build-info.json",
                       json.dumps(build_info, ensure_ascii=False, indent=2).encode("utf-8"), 0o644)
        for path in sorted(files):
            if path.is_file():
                add_to_package(archive, f"{top}/{path.relative_to(ROOT).as_posix()}", path.read_bytes())
        values = {key: config[key] for key in ("helper_port", "site_port", "package_version")}
        for opt_key in ("display_version", "deepseek_base_url", "deepseek_model", "download_concurrency"):
            if config.get(opt_key):
                values[opt_key] = config[opt_key]
        if asset_base_url:
            values["asset_base_url"] = origin(asset_base_url)
        add_to_package(archive, f"{top}/维护用/源码/helper/config.json",
                       json.dumps(values, ensure_ascii=False, indent=2).encode("utf-8"))
        py_ok, wheels_ok = _add_bundled_python(archive, top, platform, resolved_cache, verify_checksum=verify_checksum)
        if require_bundled and not (py_ok and wheels_ok):
            raise RuntimeError(f"{platform} 压缩包未成功内置 Python 与导表组件")
        if platform == "windows" and py_ok:
            for name, _, digest in WINDOWS_CERT_WHEELS:
                wheel = resolved_cache / "wheels" / name
                if wheel.is_file() and (not verify_checksum or setup_tools.sha256(wheel) == digest):
                    _unpack_wheel_to_archive(archive, wheel, f"{top}/runtime/cert-tools")
        manifest = updater.manifest_from_archive(archive, top, platform, config["package_version"])
        add_to_package(archive, f"{top}/{updater.MANIFEST_PATH}", updater.manifest_bytes(manifest), 0o644)
    return content.getvalue()


def _format_size(num_bytes):
    size = max(0, int(num_bytes or 0))
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def download_page(config, checksums, bundled_platforms=(), wheels_bundled=False, pending_platforms=None, sizes=None,
                  release=None):
    release = latest_release(expected_version=config.get("display_version")) if release is None else release
    version = escape(display_version(config.get("display_version"), release["version"] or config["package_version"]))
    internal_version = escape(config["package_version"])
    release_notes = ""
    if release["notes"]:
        items = "\n          ".join(f"<li>{escape(item)}</li>" for item in release["notes"])
        release_notes = f'''<section class="section" aria-labelledby="release-title">
      <h2 id="release-title">{escape(release["version"])} 更新说明</h2>
      <ol class="release-notes">
          {items}
      </ol>
    </section>'''
    bundled_set = set(bundled_platforms)
    pending_map = dict(pending_platforms or {})
    size_map = dict(sizes or {})
    wheel_suffix = " + 导表 + 语音转文字" if wheels_bundled else ""
    cards = []
    download_icon = (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M12 3v12m-4-4 4 4 4-4M5 15v5h14v-5"/></svg>'
    )
    for platform, (name, _launcher, status) in PACKAGE_PLATFORMS.items():
        url = f"/packages/workbench-{platform}.zip"
        size = size_map.get(url)
        size_text = f' · {escape(_format_size(size))}' if size else ""
        platform_icon = (
            '<path d="M3 6.5 10.5 5v6H3zm9-1.8L21 3v8h-9zM3 13h7.5v6L3 17.5zm9 0h9v8l-9-1.8z"/>'
            if platform == "windows"
            else '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M6 20h12m-6-4v4"/>'
        )
        icon = (
            '<span class="platform-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">'
            f'{platform_icon}</svg></span>'
        )
        if url in checksums:
            status_html = f'<span class="status">{escape(status)}</span>' if status else ""
            py_row = (
                f"<dt>启动包内置</dt><dd>Python {escape(BUNDLED_PYTHON_VERSION)}{wheel_suffix}</dd>"
                if platform in bundled_set else ""
            )
            win_tip = (
                '<dt>首次使用</dt><dd>Windows 尚待实机核对。配对后如果缺东西，按首次使用图示处理。</dd>'
                if platform == "windows" else ""
            )
            size_row = f"<dt>文件大小</dt><dd>{escape(_format_size(size))}</dd>" if size else ""
            cards.append(f'''<article class="package">
          <h3 class="platform-title">{icon}{escape(name)}{status_html}</h3>
          <p class="package-meta">版本 {version}{size_text}</p>
          <a class="download" href="{url}" aria-label="下载 {escape(name)} 启动包">{download_icon}下载启动包</a>
          <details>
            <summary>启动包详情与校验值</summary>
            <dl>{size_row}{py_row}{win_tip}<dt>启动包编号</dt><dd>{internal_version}</dd><dt>SHA-256 校验值</dt><dd><code>{escape(checksums[url])}</code></dd></dl>
          </details>
        </article>''')
        else:
            missing_text = "、".join(pending_map.get(platform) or ["安装包缓存"])
            cards.append(f'''<article class="package">
          <h3 class="platform-title">{icon}{escape(name)}</h3>
          <p class="package-meta">版本 {version}</p>
          <span class="download disabled" aria-disabled="true">暂未就绪（待准备）</span>
          <details>
            <summary>暂不可下载的原因</summary>
            <dl><dt>启动包编号</dt><dd>{internal_version}</dd><dt>公司电脑还在准备启动包</dt><dd>缺少：{escape(missing_text)}。请维护同事补齐并重启公司下载页服务，再刷新。</dd></dl>
          </details>
        </article>''')
    bundle_note = (
        "就绪的启动包已配好导表和转文字工具。"
        if bundled_set and wheels_bundled and not pending_map else
        "标着「待准备」的启动包暂时还不能下载。" if pending_map or not cards else ""
    )
    template = Template((HERE / "download.html").read_text(encoding="utf-8"))
    return template.substitute(
        packages="\n      ".join(cards), guide_url=GUIDE_ROUTE,
        visual_guide_url=VISUAL_GUIDE_ROUTE,
        local_address=f"http://{LOOPBACK}:{config['helper_port']}",
        bundle_note=bundle_note,
        release_notes=release_notes,
    ).encode("utf-8")


def _read_first_line(path):
    if not path:
        return ""
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        return ""
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                return line.strip()
    except OSError:
        return ""
    return ""


def _ensure_lan_polish_token(token_file):
    existing = _read_first_line(token_file)
    if existing:
        return existing
    token = secrets.token_urlsafe(32)
    path = Path(token_file)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.parent / f".lan-token-{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.replace(tmp, path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return token


class SiteHandler(TeamRequestMixin, FileHandler):
    def _check_helper_auth(self):
        if not getattr(self.server, "is_https", False):
            self.json(403, {"error": "公司内网代调接口必须通过 HTTPS 加密连接访问。"})
            return False
        if self.headers.get("X-WXC-Helper") != "1":
            self.json(403, {"error": "只允许工作台本机助手调用整理服务。"})
            return False
        expected = str(getattr(self.server, "lan_polish_token", "") or "").strip()
        auth = str(self.headers.get("Authorization") or "")
        provided = auth[7:].strip() if auth.startswith("Bearer ") else ""
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            self.json(401, {"error": "工作台助手身份未通过校验，请联系维护人员配置本机授权凭证。"})
            return False
        return True

    def do_GET(self):
        server = self.server
        if not self._check_lan_and_host():
            return
        if self.is_team_route(self.route):
            self.handle_team_get()
            return
        if self.route == "/":
            self.reply(200, server.download_page, "text/html; charset=utf-8")
        elif self.route == "/api/version":
            self.reply(200, server.version_payload, "application/json; charset=utf-8")
        elif self.route == "/api/update/manifest":
            values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            platforms = values.get("platform") or []
            if len(platforms) != 1 or platforms[0] not in server.update_manifests:
                self.json(404, {"error": "找不到这个平台的更新。"})
                return
            self.reply(200, server.update_manifests[platforms[0]], "application/json; charset=utf-8")
        elif self.route == "/api/update/file":
            values = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            platforms = values.get("platform") or []
            paths = values.get("path") or []
            if len(platforms) != 1 or len(paths) != 1:
                self.json(400, {"error": "更新文件请求无效。"})
                return
            try:
                rel = updater.safe_relative_path(paths[0])
            except updater.UpdateError:
                self.json(403, {"error": "拒绝读取这个路径。"})
                return
            item = server.update_file_entries.get((platforms[0], rel))
            if item is None:
                self.json(404, {"error": "这个文件不在更新范围内。"})
                return
            package_url, member = item
            with zipfile.ZipFile(io.BytesIO(server.packages[package_url]), "r") as archive:
                data = archive.read(member)
            self.reply(200, data, "application/octet-stream")
        elif self.route == "/api/polish/status":
            if not self._check_helper_auth():
                return
            api_key = _read_first_line(getattr(server, "deepseek_key_file", None))
            if not api_key:
                self.json(404, {"error": "公司下载页尚未配置 DeepSeek 密钥。"})
                return
            payload = json.dumps({
                "available": True,
                "model": getattr(server, "deepseek_model", "deepseek-flash"),
            }, ensure_ascii=False).encode("utf-8")
            self.reply(200, payload, "application/json; charset=utf-8", {"Cache-Control": "no-store"})
        elif self.route == GUIDE_ROUTE:
            self.serve_guide()
        elif self.route == VISUAL_GUIDE_ROUTE and VISUAL_GUIDE_FILE.is_file():
            self.reply(200, VISUAL_GUIDE_FILE.read_bytes(), "text/html; charset=utf-8")
        elif self.route in server.packages:
            data = server.packages[self.route]
            self.reply(200, data, "application/zip", {
                "Content-Disposition": f'attachment; filename="{self.route.rsplit("/", 1)[1]}"',
            })
        elif self.route in server.downloader_assets:
            path = server.downloader_assets[self.route]
            if path.is_file():
                self.reply(200, path.read_bytes(), "application/zip", {
                    "Content-Disposition": f'attachment; filename="{path.name}"',
                })
            else:
                self.json(404, {"error": "找不到下载器文件。"})
        elif self.route in getattr(server, "repair_assets", {}):
            path = server.repair_assets[self.route]
            if path.is_file():
                self.reply(200, path.read_bytes(), "application/octet-stream", {
                    "Content-Disposition": f'attachment; filename="{path.name}"',
                })
            else:
                self.json(404, {"error": "找不到补装资源文件。"})
        else:
            self.json(404, {"error": "找不到下载文件。"})

    def do_POST(self):
        server = self.server
        if not self._check_lan_and_host():
            return
        if self.is_team_route(self.route):
            self.handle_team_post()
            return
        if self.route != "/api/polish":
            self.json(404, {"error": "找不到接口。"})
            return
        if not self._check_helper_auth():
            return
        api_key = _read_first_line(getattr(server, "deepseek_key_file", None))
        if not api_key:
            self.json(404, {"error": "公司下载页尚未配置 DeepSeek 密钥。"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self.json(400, {"error": "请求长度无效。"})
            return
        if length <= 0 or length > 262144:
            self.json(400, {"error": "请求内容过长或为空。"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self.json(400, {"error": "请求正文必须是合法 JSON。"})
            return
        if not isinstance(body, dict):
            self.json(400, {"error": "请求正文格式无效。"})
            return
        lang = str(body.get("lang") or "").strip()
        user_prompt = str(body.get("userPrompt") or "").strip()
        if lang not in ("mandarin", "cantonese") or not user_prompt:
            self.json(400, {"error": "缺少整理语言或文稿内容。"})
            return

        import polish as polish_mod

        try:
            sys_prompt = polish_mod.load_prompt(lang)
            safe_prompt = polish_mod.sanitize_contacts(user_prompt)
            content = polish_mod.call_deepseek(
                api_key,
                getattr(server, "deepseek_base_url", polish_mod.DEFAULT_BASE_URL),
                getattr(server, "deepseek_model", polish_mod.DEFAULT_MODEL),
                sys_prompt,
                safe_prompt,
                requester=getattr(server, "deepseek_requester", None),
            )
        except polish_mod.PolishError as err:
            code = 402 if err.error_code == "deepseek_balance" else (
                401 if err.error_code == "deepseek_auth" else (
                    504 if err.error_code == "deepseek_timeout" else 502
                )
            )
            payload = json.dumps({
                "errorCode": err.error_code,
                "error": str(err),
                "stopBatch": err.stop_batch,
            }, ensure_ascii=False).encode("utf-8")
            self.reply(code, payload, "application/json; charset=utf-8", {"Cache-Control": "no-store"})
            return
        except Exception as err:
            payload = json.dumps({
                "errorCode": "deepseek_error",
                "error": f"公司内网整理服务异常（{type(err).__name__}），原始识别稿仍可正常打开。",
                "stopBatch": False,
            }, ensure_ascii=False).encode("utf-8")
            self.reply(502, payload, "application/json; charset=utf-8", {"Cache-Control": "no-store"})
            return

        payload = json.dumps({"content": content}, ensure_ascii=False).encode("utf-8")
        self.reply(200, payload, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    do_HEAD = do_GET


class DualStackSite(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()



def create_site(config, company_origin, bind, tls=None, *, cache_dir=None, verify_checksum=True,
                deepseek_key_file=None, lan_polish_token=None, deepseek_requester=None, team_data_dir=None):
    parts = urlsplit(company_origin)
    resolved_cache = Path(cache_dir) if cache_dir is not None else asset_cache_dir()
    raw_key_file = deepseek_key_file if deepseek_key_file is not None else config.get("deepseek_key_file", "~/.wxc-site/deepseek-api-key")
    resolved_key_file = Path(raw_key_file).expanduser() if raw_key_file else None
    if lan_polish_token is None:
        site_dir = resolved_key_file.parent if resolved_key_file else Path.home() / ".wxc-site"
        # 启用独立授权模式后切换到新版凭证文件，彻底作废旧启动包中曾分发的 lan-polish-token
        token_file = site_dir / "lan-polish-token-v2"
        resolved_lan_token = _ensure_lan_polish_token(token_file)
    else:
        resolved_lan_token = str(lan_polish_token or "").strip()
    packages = {}
    bundled_platforms = []
    pending_platforms = {}
    built_at = service.now().isoformat()
    for platform in PACKAGE_PLATFORMS:
        url = f"/packages/workbench-{platform}.zip"
        readiness = platform_readiness_detail(platform, resolved_cache, verify_checksum=verify_checksum)
        if not readiness["ready"]:
            pending_platforms[platform] = readiness["missing"]
            continue
        data = package(
            config, platform, asset_base_url=company_origin,
            cache_dir=resolved_cache, verify_checksum=verify_checksum, require_bundled=True,
            built_at=built_at,
        )
        packages[url] = data
        bundled_platforms.append(platform)

    downloader_assets = {}
    allowed_downloaders = {name: sha for name, sha in setup_tools.DOWNLOADER_ASSETS.values()}
    dl_dir = resolved_cache / "downloader"
    if dl_dir.is_dir():
        for name, digest in allowed_downloaders.items():
            candidate = dl_dir / name
            if candidate.is_file() and (not verify_checksum or setup_tools.sha256(candidate) == digest):
                downloader_assets[f"/assets/downloader/{name}"] = candidate

    repair_assets = {}
    ff_dir = resolved_cache / "ffmpeg"
    if ff_dir.is_dir():
        for _plat, (ff_name, _, ff_sha) in FFMPEG_ASSETS.items():
            cand = ff_dir / ff_name
            if cand.is_file() and (not verify_checksum or setup_tools.sha256(cand) == ff_sha):
                repair_assets[f"/assets/ffmpeg/{ff_name}"] = cand
    asr_dir = resolved_cache / "asr"
    if asr_dir.is_dir():
        vad_name, vad_sha = setup_tools.VAD_FILE
        vad_cand = asr_dir / vad_name
        if vad_cand.is_file() and (not verify_checksum or setup_tools.sha256(vad_cand) == vad_sha):
            repair_assets[f"/assets/asr/{vad_name}"] = vad_cand
        arc_cand = asr_dir / setup_tools.SENSEVOICE_ARCHIVE
        if arc_cand.is_file() and (not verify_checksum or setup_tools.sha256(arc_cand) == setup_tools.SENSEVOICE_ARCHIVE_SHA256):
            repair_assets[f"/assets/asr/{setup_tools.SENSEVOICE_ARCHIVE}"] = arc_cand
    whl_dir = resolved_cache / "wheels"
    if whl_dir.is_dir():
        for items in PLATFORM_ASR_WHEELS.values():
            for whl_name, _, whl_sha in items:
                cand = whl_dir / whl_name
                if cand.is_file() and (not verify_checksum or setup_tools.sha256(cand) == whl_sha):
                    repair_assets[f"/assets/wheels/{whl_name}"] = cand

    wheels_bundled = bool(PREBUNDLED_WHEELS) and all(
        (resolved_cache / "wheels" / whl_name).is_file()
        and (not verify_checksum or setup_tools.sha256(resolved_cache / "wheels" / whl_name) == whl_sha)
        for whl_name, _, whl_sha in PREBUNDLED_WHEELS
    )
    checksums = {url: hashlib.sha256(data).hexdigest() for url, data in packages.items()}
    sizes = {url: len(data) for url, data in packages.items()}
    update_manifests = {}
    update_file_entries = {}
    for package_url, data in packages.items():
        platform = package_url.rsplit("workbench-", 1)[1].removesuffix(".zip")
        top = f"视频号选题工作台助手-{platform}"
        with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
            manifest_name = f"{top}/{updater.MANIFEST_PATH}"
            raw_manifest = archive.read(manifest_name)
            manifest = updater.validate_manifest(json.loads(raw_manifest.decode("utf-8")))
            update_manifests[platform] = raw_manifest
            for entry in manifest["files"]:
                update_file_entries[(platform, entry["path"])] = (package_url, f"{top}/{entry['path']}")
    release = latest_release(expected_version=config.get("display_version"))
    page = download_page(
        config, checksums,
        bundled_platforms=bundled_platforms,
        wheels_bundled=wheels_bundled,
        pending_platforms=pending_platforms,
        sizes=sizes,
        release=release,
    )
    port = parts.port or (443 if tls else 80)
    if bind == "0.0.0.0" and socket.has_dualstack_ipv6():
        server = DualStackSite(("::", port), SiteHandler)
    else:
        server = ThreadingHTTPServer((bind, port), SiteHandler)
    try:
        if tls:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.host_header = parts.netloc
        server.packages = packages
        server.update_manifests = update_manifests
        server.update_file_entries = update_file_entries
        server.downloader_assets = downloader_assets
        server.repair_assets = repair_assets
        server.download_page = page
        server.pending_platforms = pending_platforms
        server.version_payload = json.dumps({
            "package_version": config["package_version"],
            "display_version": display_version(config.get("display_version"), release["version"] or config["package_version"]),
            "release_notes": release["notes"],
            "download_url": company_origin,
            "built_at": built_at,
        }, ensure_ascii=False).encode("utf-8")
        server.deepseek_key_file = resolved_key_file
        server.deepseek_model = str(config.get("deepseek_model") or "deepseek-flash")
        server.deepseek_base_url = str(config.get("deepseek_base_url") or "https://api.deepseek.com")
        server.lan_polish_token = resolved_lan_token
        server.is_https = bool(tls) and parts.scheme == "https"
        server.deepseek_requester = deepseek_requester
        resolved_team_dir = Path(team_data_dir).expanduser().resolve() if team_data_dir is not None else team.default_data_dir()
        server.team_store = team.TeamStore(resolved_team_dir)
        server.team_store.cleanup(startup=True)
        server.company_origin = company_origin
        server.team_port = port
        server.team_media_tickets = {}
        server.team_ticket_lock = threading.Lock()
        server.team_cleanup_stop = threading.Event()
        original_close = getattr(server, "server_close", None)

        def close_with_team_cleanup():
            server.team_cleanup_stop.set()
            if callable(original_close):
                original_close()

        if callable(original_close):
            server.server_close = close_with_team_cleanup

        def clean_team_hourly():
            while not server.team_cleanup_stop.wait(3600):
                try:
                    server.team_store.cleanup()
                except Exception:
                    continue

        if hasattr(server, "serve_forever"):
            server.team_cleanup_thread = threading.Thread(
                target=clean_team_hourly, name="team-topic-cleanup", daemon=True,
            )
            server.team_cleanup_thread.start()
        return server
    except BaseException:
        close = getattr(server, "server_close", None)
        if callable(close):
            close()
        raise


def write_launchd(path, args, company_origin):
    command = ["/usr/bin/caffeinate", "-ims", sys.executable, str(Path(__file__).resolve()),
               "--origin", company_origin, "--bind", args.bind]
    if args.cert:
        command.extend(["--cert", str(args.cert.resolve()), "--key", str(args.key.resolve())])
    data = {
        "Label": LABEL, "UserName": getpass.getuser(), "ProgramArguments": command,
        "WorkingDirectory": str(ROOT), "RunAtLoad": True, "KeepAlive": True,
    }
    with path.open("xb") as handle:
        plistlib.dump(data, handle)


def main():
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", help="浏览器使用的地址，带协议和端口")
    parser.add_argument("--bind", default="0.0.0.0", help="需要时填写公司 Wi-Fi 的本机 IP")
    parser.add_argument("--cert", type=Path, help="公司网页已有且浏览器信任的 HTTPS 证书")
    parser.add_argument("--key", type=Path, help="与网页证书对应的私钥")
    parser.add_argument("--write-launchd", type=Path, help="生成开机启动文件，由维护人员另行安装")
    parser.add_argument("--prepare-assets", action="store_true", help="预先下载并核对自带 Python 与下载器缓存")
    args = parser.parse_args()
    if args.prepare_assets:
        print(json.dumps(prepare_assets(), ensure_ascii=False, indent=2))
        return
    if bool(args.cert) != bool(args.key):
        parser.error("HTTPS 需要同时给出网页证书和私钥")
    value = args.origin
    if not value:
        host = subprocess.check_output(["/usr/sbin/scutil", "--get", "LocalHostName"], text=True).strip().lower()
        value = f"{'https' if args.cert else 'http'}://{host}.local:{config['site_port']}"
    company_origin = origin(value)
    if company_origin.startswith("https://") != bool(args.cert):
        parser.error("网页地址的协议必须与证书参数一致")
    if args.write_launchd:
        write_launchd(args.write_launchd, args, company_origin)
        print(f"已生成 {args.write_launchd}，请按交付说明安装。")
        return
    tls = None
    if args.cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.cert, args.key)
    with create_site(config, company_origin, args.bind, tls) as server:
        print(f"公司启动包下载页已启动 {company_origin}", flush=True)
        print("请保持接电及开盖。启动包版本和校验值可在网页查看。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
