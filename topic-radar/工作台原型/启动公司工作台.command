#!/bin/bash
set -e
cd "$(dirname "$0")/.."
PY="$HOME/.workbuddy/binaries/python/envs/default/bin/python"
if [ ! -x "$PY" ]; then
    PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo "请先安装 WorkBuddy 或 Python 3.9 及以上版本。"
    read -r -p "按回车退出..." || true
    exit 1
fi
if [ "${1:-}" = "--write-launchd" ] || [ "${1:-}" = "--prepare-assets" ]; then
    exec "$PY" '维护用/源码/helper/site.py' "$@"
fi
if [ "$#" -gt 0 ]; then
    exec /usr/bin/caffeinate -ims "$PY" '维护用/源码/helper/site.py' "$@"
fi
if ! /usr/bin/caffeinate -ims "$PY" '维护用/源码/helper/site.py'; then
    read -r -p "网页启动失败。请把上面的提示发给维护同事，按回车退出..." || true
    exit 1
fi
