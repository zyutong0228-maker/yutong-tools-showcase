#!/bin/bash
set -e
cd "$(dirname "$0")"

ARCH="$(uname -m)"
if [ -f "runtime/platform.txt" ]; then
    PKG_PLATFORM="$(tr -d ' \r\n' < "runtime/platform.txt")"
    if [ "$PKG_PLATFORM" = "mac-arm64" ] && [ "$ARCH" = "x86_64" ]; then
        echo "你下载的是 Apple 芯片（M 系列）版本，但这台电脑是 Intel 芯片 Mac，无法运行。"
        echo "请回到公司下载页，重新下载「Mac · Intel 芯片」版本。"
        read -r -p "按回车退出..." || true
        exit 1
    fi
fi

if [ -d "runtime" ]; then
    # 清除浏览器下载带上的苹果隔离标记（自带 Python 和转文字用的 ffmpeg 都在 runtime 里），
    # 防止第一次出稿时系统拦下 ffmpeg、要同事去隐私与安全性里点「仍然允许」。
    xattr -dr com.apple.quarantine "runtime" 2>/dev/null || true
fi

# --- 试运行自带 Python 开始 ---
# 系统有时会拦下启动包自带的 Python：不提示的话终端闪一下就没了，同事不知道怎么办。
BUNDLED_PY=""
SKIP_PY=""
for cand in "$PWD/runtime/python/bin/python3.12" "$PWD/runtime/python/bin/python3"; do
    if [ -e "$cand" ]; then
        BUNDLED_PY="$cand"
        break
    fi
done
if [ -n "$BUNDLED_PY" ]; then
    TRIAL_LIMIT="${WXC_PY_TRIAL_SECONDS:-20}"
    TRIAL_LOG="$(mktemp "${TMPDIR:-/tmp}/wxc-python-trial.XXXXXX")"
    set +e
    "$BUNDLED_PY" -c 'pass' >"$TRIAL_LOG" 2>&1 &
    TRIAL_PID=$!
    TRIAL_STATUS=""
    TICKS=0
    while kill -0 "$TRIAL_PID" 2>/dev/null; do
        if [ "$TICKS" -ge $((TRIAL_LIMIT * 4)) ]; then
            kill -9 "$TRIAL_PID" 2>/dev/null
            wait "$TRIAL_PID" 2>/dev/null
            TRIAL_STATUS=124
            break
        fi
        sleep 0.25
        TICKS=$((TICKS + 1))
    done
    if [ -z "$TRIAL_STATUS" ]; then
        wait "$TRIAL_PID"
        TRIAL_STATUS=$?
    fi
    set -e
    if [ "$TRIAL_STATUS" -ne 0 ]; then
        if ! grep -Eqi 'PermissionError|Traceback \(most recent call last\)' "$TRIAL_LOG"; then
            if grep -Eqi 'operation not permitted|developer cannot be verified|cannot be opened because.*(verified|malicious)|无法验证开发者|不受信任的开发者' "$TRIAL_LOG"; then
                rm -f "$TRIAL_LOG"
                echo ""
                echo "工作台自带的 Python 被这台 Mac 拦下了，助手没能启动。"
                echo "请这样放行："
                echo "1. 打开「系统设置 → 隐私与安全性」，滑到最底部；"
                echo "2. 找到“已阻止使用 python3.12”，点「仍要打开」，输入开机密码；"
                echo "3. 再重新双击「启动工作台助手」。"
                echo ""
                read -r -p "看完按回车关闭这个窗口..." || true
                exit 1
            fi
        fi
        # Python 已启动后的权限报错也不是系统拦截，后面继续试其他 Python。
        SKIP_PY="$BUNDLED_PY"
    fi
    rm -f "$TRIAL_LOG"
fi
# --- 试运行自带 Python 结束 ---

PY=""
for cand in \
    "$PWD/runtime/python/bin/python3.12" \
    "$PWD/runtime/python/bin/python3"
do
    if [ -n "$SKIP_PY" ] && [ "$cand" = "$SKIP_PY" ]; then
        continue
    fi
    if [ -x "$cand" ] && "$cand" -c 'import sys, ssl, openpyxl; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        PY="$cand"
        break
    fi
done

if [ -z "$PY" ]; then
    WB_PY="$HOME/.workbuddy/binaries/python/envs/default/bin/python"
    if [ -x "$WB_PY" ] && "$WB_PY" -c 'import sys, ssl; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        PY="$WB_PY"
    fi
fi

if [ -z "$PY" ]; then
    if [ -d "runtime/python" ]; then
        echo "启动包自带的 Python（或内置组件）不完整/无法运行，正在查找电脑里已有的 Python…"
    else
        echo "当前启动包里没有自带 Python，正在查找电脑里已有的 Python…"
    fi
    SYS_PY="$(command -v python3 || true)"
    if [ "$SYS_PY" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
        echo ""
        echo "这台 Mac 还没有装 Python。接下来如果系统弹出「安装命令行开发者工具」："
        echo "1. 点弹窗里的「安装」，大约需要等待几分钟；"
        echo "2. 安装完成后，再回来双击一次「启动工作台助手.command」即可。"
        echo "（也可以直接回公司下载页，重新下载自带 Python 的完整启动包。）"
        echo ""
    fi
    if [ -n "$SYS_PY" ] && "$SYS_PY" -c 'import sys, ssl; sys.exit(sys.version_info < (3, 9))'; then
        PY="$SYS_PY"
    fi
fi

if [ -z "$PY" ]; then
    echo "请先安装 Python 3.9 及以上版本，或重新下载完整启动包。"
    read -r -p "按回车退出..." || true
    exit 1
fi

if [ "$#" -eq 0 ]; then
    set -- --open
fi

if "$PY" '维护用/源码/helper/updater.py' --startup; then
    UPDATE_STATUS=0
else
    UPDATE_STATUS=$?
fi
if [ "$UPDATE_STATUS" -eq 2 ]; then
    echo "旧版恢复失败。请回公司下载页下载完整启动包，或把排查手册交给 AI 助手处理。"
    read -r -p "按回车退出..." || true
    exit 1
fi

while true; do
    set +e
    "$PY" '维护用/源码/helper/server.py' "$@"
    SERVER_STATUS=$?
    set -e
    if [ "$SERVER_STATUS" -ne 42 ]; then
        break
    fi
    if "$PY" '维护用/源码/helper/updater.py' --apply; then
        UPDATE_STATUS=0
    else
        UPDATE_STATUS=$?
    fi
    if [ "$UPDATE_STATUS" -eq 2 ]; then
        echo "旧版恢复失败。请回公司下载页下载完整启动包，或把排查手册交给 AI 助手处理。"
        read -r -p "按回车退出..." || true
        exit 1
    fi
    if [ "$UPDATE_STATUS" -ne 0 ]; then
        echo "这次更新没有安装，旧版未改动，正在重新打开旧版。"
    fi
done

if [ "$SERVER_STATUS" -ne 0 ]; then
    read -r -p "启动失败。请把上面的提示发给维护同事，按回车退出..." || true
    exit 1
fi
