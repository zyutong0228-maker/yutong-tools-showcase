#!/bin/bash
# Start only prepared local services; never stop an unrelated/existing service.
set -euo pipefail
cd "$(dirname "$0")"
source scripts/_env.sh
ensure_modern_node
BACKEND_PY="$PWD/backend/venv/bin/python"
if [ ! -x "$BACKEND_PY" ] || [ ! -f backend/venv/.requirements.sha256 ] || \
   [ "$(shasum -a 256 backend/requirements.txt | awk '{print $1}')" != "$(cat backend/venv/.requirements.sha256)" ] || \
   [ ! -f frontend/node_modules/.fupan-lock.sha256 ] || \
   [ "$(shasum -a 256 frontend/package-lock.json | awk '{print $1}')" != "$(cat frontend/node_modules/.fupan-lock.sha256)" ] || \
   [ ! -f frontend/node_modules/vite/bin/vite.js ]; then
    echo "项目依赖尚未安装或已变更，请先在项目目录运行：./scripts/install.sh"
    exit 1
fi
for PORT in 8000 5173; do
    if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
        echo "端口 $PORT 已有服务，请先确认并自行停止；本次未停止任何已有进程。"
        exit 1
    fi
done
# main.py loads AI credentials through the existing safe local config reader.
# Validate activation/ledger before main.py can initialize the old default DB.
PYTHONPATH=backend "$BACKEND_PY" - <<'PY'
from contextlib import closing
import settings
from application_db import phase3_enabled, current_target
if not phase3_enabled():
    raise SystemExit('新版数据库尚未激活，请先完成 v10 数据库初始化后再启动；本次未打开旧库。')
with closing(current_target().connect()) as conn:
    if conn.execute('PRAGMA user_version').fetchone()[0] != 10:
        raise SystemExit('新版服务要求已显式升级的v10数据库；启动不会自动迁移。')
PY
BACKEND_PID=""
FRONTEND_PID=""
cleanup() {
    trap - EXIT INT TERM
    for PID in "$FRONTEND_PID" "$BACKEND_PID"; do
        if [ -n "$PID" ]; then
            kill "$PID" 2>/dev/null || true
            wait "$PID" 2>/dev/null || true
        fi
    done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$BACKEND_PY" backend/main.py > backend/server.log 2>&1 &
BACKEND_PID=$!
wait_http() {
    local url="$1" pid="$2" attempt
    for attempt in {1..30}; do
        if ! kill -0 "$pid" 2>/dev/null; then return 1; fi
        if curl --fail --silent --max-time 2 "$url" >/dev/null; then return 0; fi
        sleep 1
    done
    return 1
}
if ! wait_http http://127.0.0.1:8000/api/auth/status "$BACKEND_PID"; then
    echo "后端启动失败，请检查 backend/server.log；本次启动的进程将退出。"
    exit 1
fi
(cd frontend && exec node node_modules/vite/bin/vite.js --port 5173 --strictPort) > frontend/server.log 2>&1 &
FRONTEND_PID=$!
if ! wait_http http://127.0.0.1:5173/ "$FRONTEND_PID"; then
    echo "前端启动失败，请检查 frontend/server.log；本次启动的后端也将退出。"
    exit 1
fi
printf '\n服务已就绪：http://127.0.0.1:5173\n按回车或 Ctrl+C 停止本次启动的两个服务。\n'
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
    if read -r -t 1; then exit 0; fi
    # A closed input stream ends a non-interactive launch instead of orphaning it.
    if [ ! -t 0 ]; then exit 0; fi
done
echo "一个服务已退出，请检查对应server.log；另一个服务也将停止。"
exit 1
