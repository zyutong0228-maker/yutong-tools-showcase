#!/usr/bin/env python3
"""把共用代码和各技能说明组装成可上传的技能 ZIP。

用法：python3 维护用/源码/build.py
输出：维护用/打包输出/<技能目录>/ 和 .zip；同时把 5 个 ZIP 用中文名复制到工作目录的「团队技能/」，上传 WorkBuddy 用那里的。

- 共用代码只在 维护用/源码/common 里改，这里按需复制进每个技能，并校验各份内容一致。
- SKILL.md 里的 {{include:文件名}} 会替换成 维护用/源码/shared/ 下对应文件的内容。
- 不打包任何视频、数据、证书、私钥、运行目录或下载器、模型等二进制文件。
"""

import hashlib
import re
import shutil
import sys
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
COMMON = SRC / "common"
SHARED = SRC / "shared"
DIST = SRC.parent / "打包输出"
TEAM = SRC.parent.parent / "团队技能"
TEAM_NAMES = {
    "wechat-channels-video-download": "视频号主页批量下载.zip",
    "wechat-channels-data-export": "视频号真实数据抓取.zip",
    "wechat-channels-transcription": "视频转文字、粤语普通话稿.zip",
    "wechat-channels-all-in-one": "视频号素材一条龙.zip",
    "wechat-channels-topic-radar": "视频号关键词选题雷达.zip",
}

BASE = ["__init__", "util", "system_command", "paths", "manifest", "media", "excel", "report", "setup_tools", "reaction_migration"]
NETWORK = ["api", "feeds", "works", "service", "network"]

SKILLS = {
    "wechat-channels-video-download": {
        "modules": BASE + NETWORK + ["media", "download", "organize"],
        "extras": [],
    },
    "wechat-channels-data-export": {
        "modules": BASE + NETWORK + ["organize"],
        "extras": [],
    },
    "wechat-channels-transcription": {
        # 不带下载器、证书、上网设置相关代码；feeds 只用于整理文件夹名，不联网。
        "modules": BASE + ["feeds", "organize", "language", "transcribe", "sensevoice_worker"],
        "extras": ["glossary.txt"],
    },
    "wechat-channels-all-in-one": {
        "modules": BASE + NETWORK + ["media", "download", "organize", "language", "transcribe", "sensevoice_worker"],
        "extras": ["glossary.txt"],
    },
    "wechat-channels-topic-radar": {
        "modules": BASE + NETWORK + ["download", "radar"],
        "extras": [],
        "assets": [("common/wxc/inject/global.js", "scripts/wxc/inject/global.js")],
    },
}

FORBIDDEN = re.compile(r"\.(mp4|mov|wav|db|key|pem|bin|xlsx)$|data\.db|certs/|\.channels-.*-runtime", re.IGNORECASE)


def render(text):
    def replace(match):
        name = match.group(1).strip()
        path = SHARED / name
        if not path.is_file():
            raise SystemExit(f"找不到要插入的文件：{path}")
        return path.read_text(encoding="utf-8").strip()

    return re.sub(r"\{\{include:([^}]+)\}\}", replace, text)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build():
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    hashes = {}
    for skill, spec in SKILLS.items():
        source = SRC / skill
        target = DIST / skill
        scripts = target / "scripts"
        (scripts / "wxc").mkdir(parents=True)
        shutil.copy2(COMMON / "wxc.py", scripts / "wxc.py")
        for module in spec["modules"]:
            src = COMMON / "wxc" / f"{module}.py"
            dst = scripts / "wxc" / f"{module}.py"
            shutil.copy2(src, dst)
            hashes.setdefault(module, set()).add(digest(dst))
        for extra in spec["extras"]:
            shutil.copy2(SHARED / extra, target / extra)
        for src_rel, dst_rel in spec.get("assets", []):
            asset_src = SRC / src_rel
            asset_dst = target / dst_rel
            asset_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset_src, asset_dst)
        (target / "SKILL.md").write_text(render((source / "SKILL.md").read_text(encoding="utf-8")), encoding="utf-8")
        for path in target.rglob("*"):
            if FORBIDDEN.search(path.as_posix()):
                raise SystemExit(f"不该打包的文件：{path}")
        archive = DIST / f"{skill}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(target.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    zf.write(path, path.relative_to(DIST).as_posix())
        print(f"已生成 {archive.name}")
    TEAM.mkdir(exist_ok=True)
    for skill, name in TEAM_NAMES.items():
        shutil.copy2(DIST / f"{skill}.zip", TEAM / name)
    print(f"已复制到 {TEAM}")
    mismatched = [m for m, values in hashes.items() if len(values) != 1]
    if mismatched:
        raise SystemExit(f"共用代码副本不一致：{mismatched}")
    print("共用代码各副本一致")


if __name__ == "__main__":
    sys.exit(build())
