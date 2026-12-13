#!/bin/zsh
# 视频号选题工作台 · 一键重置下载器运行状态
#
# 什么时候用：
#   1. 工作台页面提示「脚本已装好，但微信还没加载它」，重启微信多次无效
#   2. 视频号能打开但没有下载按钮
#   3. 视频号黑屏 / 视频播不出来
#   4. ~/.wx-channels/downloader.log 里出现 127.0.0.1:xxxxx connection refused
#
# 它做什么：停掉下载器并恢复上网设置 → 把旧运行库备份到桌面 → 重建运行库
# 它不动：证书、global.js、工具本体、你的下载文件；不会私自改上网设置

set -u
cd "$(dirname "$0")" || exit 1
PKG="$PWD"
STATE="$HOME/.wx-channels"
STAMP=$(date +%Y%m%d-%H%M%S)
BACKUP="$HOME/Desktop/工作台运行状态备份-$STAMP"

echo "=============================================="
echo " 视频号选题工作台 · 重置下载器运行状态"
echo "=============================================="
echo

PY=""
for cand in \
  "$PKG/runtime/python/bin/python3.12" \
  "$PKG/runtime/python/bin/python3" \
  "$HOME/.workbuddy/binaries/python/envs/default/bin/python"
do
  if [ -x "$cand" ]; then
    PY="$cand"
    break
  fi
done
if [ -z "$PY" ]; then
  PY="$(command -v python3 || true)"
fi

WXC="$PKG/维护用/源码/common/wxc.py"
if [ -z "$PY" ] || [ ! -f "$WXC" ]; then
  echo "✗ 没找到可用的 Python 或共用程序：$WXC"
  echo "  请把本脚本放在解压后的工作台启动包根目录里再双击运行。"
  echo
  read -r "?按回车关闭…"
  exit 1
fi

echo "① 停止当前下载器并核对恢复上网设置…"
"$PY" "$WXC" env stop 2>&1 | sed 's/^/   /'
echo

echo "② 备份旧运行库和日志到桌面…"
mkdir -p "$BACKUP"
moved=0
for f in data.db data.db-wal data.db-shm downloader.log config.generated.yaml; do
  if [ -f "$STATE/$f" ]; then
    cp "$STATE/$f" "$BACKUP/" 2>/dev/null && moved=$((moved+1))
  fi
done
echo "   已备份 $moved 个文件 → $BACKUP"
echo

echo "③ 清理旧运行库（下次启动下载器会自动重建）…"
rm -f "$STATE/data.db" "$STATE/data.db-wal" "$STATE/data.db-shm"
echo "   已清掉旧运行库（证书、global.js、工具与你的视频均保留未动）"
echo

echo "=============================================="
echo "重置完成！接下来请："
echo "  1. 回到工作台网页（http://127.0.0.1:8766），重新点击「搜索视频」并同意临时调整上网设置"
echo "  2. 如提示需要重开微信，按 ⌘Q 完全退出微信（确认程序坞小圆点消失）再重开"
echo "  3. 打开微信左侧「视频号」并点开任意一条视频，检查是否出现下载按钮"
echo
echo "如果仍然没有按钮，请把桌面备份目录里的 downloader.log 和报错截图发给维护同事。"
echo "=============================================="
echo
read -r "?按回车关闭…"
