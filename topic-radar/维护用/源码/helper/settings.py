"""工作台和启动包共用的地址配置、自带 Python 指纹与静态文件清单。"""

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
COMMON = HERE.parent / "common"
PAGE_DIR = ROOT / "工作台原型"
PAGE_FILE = "视频号选题工作台-原型.html"
TEAM_PAGE_FILE = PAGE_DIR / "团队选题.html"
TEAM_QRCODE_FILE = PAGE_DIR / "qrcodegen.js"
TEAM_CSS_FILE = PAGE_DIR / "团队选题.css"
TEAM_LOCAL_JS_FILE = PAGE_DIR / "团队选题-本机.js"
TEAM_LEADER_JS_FILE = PAGE_DIR / "团队选题-领导.js"
GUIDE_FILE = ROOT / "维护用" / "文档" / "工作台排查手册.md"
GUIDE_ROUTE = "/workbench-guide.md"
GUIDE_HINT = "把排查手册发给你电脑上的 AI 助手。手册在启动包里的「维护用/文档/工作台排查手册.md」。"
ASSETS = {
    "/": PAGE_DIR / PAGE_FILE,
    "/" + PAGE_FILE: PAGE_DIR / PAGE_FILE,
    "/team-local.css": TEAM_CSS_FILE,
    "/team-local.js": TEAM_LOCAL_JS_FILE,
}
CONFIG = HERE / "config.json"
RELEASE_NOTES_FILE = ROOT / "更新说明.md"
LOOPBACK = "127.0.0.1"

BUNDLED_PYTHON_RELEASE = "20261124"
BUNDLED_PYTHON_VERSION = "3.12.16"
PYTHON_BASE_URL = (
    f"https://github.com/astral-sh/python-build-standalone/releases/download/{BUNDLED_PYTHON_RELEASE}/"
)
# 来自 astral-sh/python-build-standalone 官方 20261124 发布的 SHA256SUMS
PYTHON_ASSETS = {
    "mac-arm64": (
        f"cpython-{BUNDLED_PYTHON_VERSION}+{BUNDLED_PYTHON_RELEASE}-aarch64-apple-darwin-install_only_stripped.tar.gz",
        "9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f",
        "lib/python3.12/site-packages",
    ),
    "mac-x86_64": (
        f"cpython-{BUNDLED_PYTHON_VERSION}+{BUNDLED_PYTHON_RELEASE}-x86_64-apple-darwin-install_only_stripped.tar.gz",
        "6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd",
        "lib/python3.12/site-packages",
    ),
    "windows": (
        f"cpython-{BUNDLED_PYTHON_VERSION}+{BUNDLED_PYTHON_RELEASE}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "96694b50dcfde13d56e40346ddaa552a9cd650290e9b933cecf83c1d82226960",
        "Lib/site-packages",
    ),
}
# 纯 Python wheel，预置进自带 Python 让新同事解压即有导表能力
PREBUNDLED_WHEELS = (
    (
        "openpyxl-3.1.5-py2.py3-none-any.whl",
        "https://files.pythonhosted.org/packages/c0/da/977ded879c29cbd04de313843e76868e6e13408a94ed6b987245dc7c8506/openpyxl-3.1.5-py2.py3-none-any.whl",
        "5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2",
    ),
    (
        "et_xmlfile-2.0.0-py3-none-any.whl",
        "https://files.pythonhosted.org/packages/c1/8b/5fe2cc11fee489817272089c4203e679c63b570a5aaeb18d852ae3cbba6a/et_xmlfile-2.0.0-py3-none-any.whl",
        "7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa",
    ),
)


# 按平台预置进自带 Python 3.12 site-packages 的语音转文字引擎（sherpa-onnx 2.0.3 + sherpa-onnx-core 2.0.3 + numpy 2.5.5）
SHERPA_ONNX_VERSION = "2.0.3"
NUMPY_VERSION = "2.5.5"
PLATFORM_ASR_WHEELS = {
    "mac-arm64": (
        (
            "sherpa_onnx-2.0.3-cp312-cp312-macosx_11_0_arm64.whl",
            "https://files.pythonhosted.org/packages/6f/03/f31a77cf9175ed5fd89a7b2bc09eeb7ece94c1f6422c37ac1a914504c519/sherpa_onnx-2.0.3-cp312-cp312-macosx_11_0_arm64.whl",
            "2cd31b9dd8d5bed1629905c15fbf16b9bba56e77a13eb9229674382afe324b93",
        ),
        (
            "sherpa_onnx_core-2.0.3-py3-none-macosx_11_0_arm64.whl",
            "https://files.pythonhosted.org/packages/f1/36/0c887684a033f6de0a5e3c0e7a244330fd1fb1a89a9917da70aff4ff6e59/sherpa_onnx_core-2.0.3-py3-none-macosx_11_0_arm64.whl",
            "ca19ab0ae8c78b9a0a987ebd1aa69b73e3b7490733646e831db46260dab85316",
        ),
        (
            "numpy-2.5.5-cp312-cp312-macosx_11_0_arm64.whl",
            "https://files.pythonhosted.org/packages/5c/f4/06db317e93dd6d618786004c1761214b113832bb77294c8513776956702a/numpy-2.5.5-cp312-cp312-macosx_11_0_arm64.whl",
            "b96e9ee49ccbdb5676359f852a4497f7a9c5df6c377d8877f5330d6fd3ff42e4",
        ),
    ),
    "mac-x86_64": (
        (
            "sherpa_onnx-2.0.3-cp312-cp312-macosx_10_15_x86_64.whl",
            "https://files.pythonhosted.org/packages/6c/4d/044a5a159e2a9ce660e1faa8b6935f7df5e3dc2ef36643ba142d69e95464/sherpa_onnx-2.0.3-cp312-cp312-macosx_10_15_x86_64.whl",
            "f8f2accab6d2b350fefe62d474541bdd804b88345d22eae773e0b54b6e55e348",
        ),
        (
            "sherpa_onnx_core-2.0.3-py3-none-macosx_10_15_x86_64.whl",
            "https://files.pythonhosted.org/packages/ac/41/adb2da4fc7c89da4e6dd93a6538a3612aa169af27972db0870e711e68e42/sherpa_onnx_core-2.0.3-py3-none-macosx_10_15_x86_64.whl",
            "6a86b5dc271aca8aa69e8311cb6f1c0726cb6c0f94f1547b14e3eb9f9375c9fb",
        ),
        (
            "numpy-2.5.5-cp312-cp312-macosx_10_13_x86_64.whl",
            "https://files.pythonhosted.org/packages/20/74/5b99f425938870958d43dc9f7b17c684e793ce47ec46b7885cdc7acea285/numpy-2.5.5-cp312-cp312-macosx_10_13_x86_64.whl",
            "7da9a248f149cfbb220c6da964a59c8d051d516704f7758acfb81eb382a05d97",
        ),
    ),
    "windows": (
        (
            "sherpa_onnx-2.0.3-cp312-cp312-win_amd64.whl",
            "https://files.pythonhosted.org/packages/fa/ce/98bf6f1defe9aab41776f8d1c76ccae650d1e0ab89264933c49e7a54976c/sherpa_onnx-2.0.3-cp312-cp312-win_amd64.whl",
            "3bb7862b9e02c78deda2d201d56e1dacc203a1519d4b800782a471e1f0a9a18e",
        ),
        (
            "sherpa_onnx_core-2.0.3-py3-none-win_amd64.whl",
            "https://files.pythonhosted.org/packages/86/60/267823e104a5856b38601784ae6ca388cd00f219b49c8e78de380ceb63b0/sherpa_onnx_core-2.0.3-py3-none-win_amd64.whl",
            "798ba3803b6461bac9eca5a7f3927f04e7a54173155e3f0479e6abd89bb4bc59",
        ),
        (
            "numpy-2.5.5-cp312-cp312-win_amd64.whl",
            "https://files.pythonhosted.org/packages/d1/71/b1ce51834c21020d189332979d38ba7350eb6cd7ca8c8ec424a663b0ca6f/numpy-2.5.5-cp312-cp312-win_amd64.whl",
            "919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30",
        ),
    ),
}

WINDOWS_CERT_WHEELS = (
    (
        "cryptography-50.0.2-cp39-abi3-win_amd64.whl",
        "https://files.pythonhosted.org/packages/f6/b6/a1faf3a27ae9405fb34b1713cc73b2d8a26b04d5c561578fa2e6ef3e5bb9/cryptography-50.0.2-cp39-abi3-win_amd64.whl",
        "4e81d95e5bafc2d6e34e4bed780e53e4d5b9a2f928573428aa4d35fbec1eb0de",
    ),
    (
        "cffi-2.1.1-cp312-cp312-win_amd64.whl",
        "https://files.pythonhosted.org/packages/d9/79/615cc094e2fb508cade7de88d3b4f6c4ec2bab695c97bce9153dc65aadf5/cffi-2.1.1-cp312-cp312-win_amd64.whl",
        "f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a",
    ),
    (
        "pycparser-3.12-py3-none-any.whl",
        "https://files.pythonhosted.org/packages/b6/ae/315bbeee126a769cbde43cf4908acb4b40408d8bf8bbf334dd7368d8dadf/pycparser-3.12-py3-none-any.whl",
        "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    ),
)


# 按平台预置独立 FFmpeg 程序（从官方 imageio-ffmpeg 0.8.1 wheel 提取独立可执行文件）
FFMPEG_WHEEL_VERSION = "0.8.1"
FFMPEG_ASSETS = {
    "mac-arm64": (
        "imageio_ffmpeg-0.8.1-py3-none-macosx_12_0_arm64.whl",
        "https://files.pythonhosted.org/packages/2b/47/9f9b654f853598bae0850fa22bba168103e45d31b5a2a893ed474f28d54a/imageio_ffmpeg-0.8.1-py3-none-macosx_12_0_arm64.whl",
        "5636d691e36e5274b13fe38182b1f627b2e35dcecc63944012c2470f9484fc45",
    ),
    "mac-x86_64": (
        "imageio_ffmpeg-0.8.1-py3-none-macosx_10_13_x86_64.whl",
        "https://files.pythonhosted.org/packages/da/24/2c3a7c69453bfb8374ddbbb5007346bad4a4247bc86882f3521cd615f929/imageio_ffmpeg-0.8.1-py3-none-macosx_10_13_x86_64.whl",
        "9538a10e598257263b5de1a1c1b86e7603417bc219245b1e279b452e5e48cc20",
    ),
    "windows": (
        "imageio_ffmpeg-0.8.1-py3-none-win_amd64.whl",
        "https://files.pythonhosted.org/packages/82/0c/a1d49f3dd2688bd750b4986f8e271ad11f8e729a896070ea25f587b44da8/imageio_ffmpeg-0.8.1-py3-none-win_amd64.whl",
        "f27ca4cb85e2d4946deedbce1a81245dfd942a2bcf94b53676fb3956aa95bf1b",
    ),
}


def asset_cache_dir():
    override = os.environ.get("WXC_ASSET_CACHE", "").strip()
    return Path(override).expanduser().resolve() if override else ROOT / "微信视频号工具" / "工作台分发缓存"


def origin(value):
    parts = urlsplit(value)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or not re.fullmatch(r"[a-z0-9.-]+", parts.hostname)
            or parts.username is not None or parts.path or parts.query or parts.fragment):
        raise ValueError("公司网页地址要写完整协议、电脑名和端口，结尾不要带斜杠")
    port = parts.port
    default = 443 if parts.scheme == "https" else 80
    canonical = f"{parts.scheme}://{parts.hostname}"
    if port and port != default:
        canonical += f":{port}"
    if value != canonical:
        raise ValueError(f"请用浏览器地址栏显示的网页地址 {canonical}")
    return canonical


def load_config():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    for name in ("helper_port", "site_port"):
        if type(config[name]) is not int or not 1024 <= config[name] <= 65535:
            raise ValueError(f"{name} 要填 1024 至 65535 之间的数字")
    base = config.get("asset_base_url", "")
    if base:
        config["asset_base_url"] = origin(str(base))
    return config


def display_version(value, fallback=""):
    text = str(value or "").strip()
    if re.fullmatch(r"V\d+\.\d+\.\d+", text):
        return text
    return str(fallback or "")


def latest_release(root=ROOT, expected_version=None):
    empty = {"version": "", "notes": []}
    expected = display_version(expected_version)
    if expected_version is not None and not expected:
        return empty
    path = Path(root) / RELEASE_NOTES_FILE.name
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return empty
    version = ""
    notes = []
    found = False
    valid = True
    for line in lines:
        if line.startswith("## "):
            if found:
                break
            match = re.match(r"^##\s+(V\d+\.\d+\.\d+)(?=\s|（|$).*$", line.strip())
            if not match:
                return empty
            found = True
            version = match.group(1)
            if expected and version != expected:
                return empty
            continue
        if not found or not line.strip():
            continue
        item = re.match(r"^\s*(\d+)[.、]\s+(.+?)\s*$", line)
        if not item or item.group(1) != str(len(notes) + 1):
            valid = False
            break
        notes.append(item.group(2))
    if not found or not valid or not notes:
        return empty
    return {"version": version, "notes": notes}


def config_script(**values):
    return ("window.WXC_WORKBENCH = " + json.dumps(values, ensure_ascii=True) + ";\n").encode()


def file_type(path):
    if path.suffix == ".css":
        return "text/css; charset=utf-8"
    if path.suffix == ".js":
        return "text/javascript; charset=utf-8"
    if path.suffix == ".png":
        return "image/png"
    if path.suffix == ".jpg":
        return "image/jpeg"
    if path.suffix == ".mp4":
        return "video/mp4"
    return "text/html; charset=utf-8"
