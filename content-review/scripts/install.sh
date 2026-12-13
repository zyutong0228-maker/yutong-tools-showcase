#!/usr/bin/env bash
# Project-local installation only. Does not start services or open a database.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
source scripts/_env.sh
ensure_modern_node
BACKEND_PY="$(ensure_backend_python)"
"$BACKEND_PY" -m pip check
npm --prefix frontend ci
shasum -a 256 frontend/package-lock.json | awk '{print $1}' > frontend/node_modules/.fupan-lock.sha256
printf '\n安装完成。启动前请先激活本地 v10 数据库（可用 scripts/phase3_admin.py 初始化）。\n'
