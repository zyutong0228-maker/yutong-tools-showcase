#!/bin/bash
# 视频号一键下载：在访达里双击打开。
cd "$(dirname "$0")" || exit 1
export WXC_WORKSPACE="$PWD"
APP="$PWD/维护用/源码/common/download_app.py"
# 优先用带 Excel 组件的 Python
for PY in "$HOME/.workbuddy/binaries/python/envs/default/bin/python3" /usr/local/bin/python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
  [ -x "$PY" ] && break
done
if [ ! -f "$APP" ]; then
  echo "找不到程序文件：$APP"
  read -r -p "按回车键关闭窗口……"
  exit 1
fi
# caffeinate：程序运行期间电脑不会自动睡眠
exec /usr/bin/caffeinate -i "$PY" "$APP"
