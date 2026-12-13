# 共享环境约定：后端统一用项目 venv，前端统一用 Node >= 21（node --test 的 glob 参数需要）。
# 用法（调用方需先 cd 到项目根或直接用绝对路径 source）：
#   source scripts/_env.sh
#   BACKEND_PY="$(ensure_backend_python)"   # 只往 stdout 输出 venv python 路径，日志走 stderr
#   ensure_modern_node                       # 就地修改 PATH，无输出
# 被 source 使用，不要直接执行。

_FUPAN_ENV_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

ensure_backend_python() {
  local venv_dir="$_FUPAN_ENV_ROOT/backend/venv"
  local venv_py="$venv_dir/bin/python"
  local req="$_FUPAN_ENV_ROOT/backend/requirements.txt"
  local stamp="$venv_dir/.requirements.sha256"

  if [ ! -x "$venv_py" ]; then
    if [ -d "$venv_dir" ]; then
      echo "错误：backend/venv 存在但不可用（venv 不可跨机器/跨路径复制）。" >&2
      echo "请删除后重试：rm -rf backend/venv" >&2
      return 1
    fi
    echo "首次运行，正在创建后端虚拟环境..." >&2
    python3 -m venv "$venv_dir" || return 1
  fi

  # 依赖只在 requirements.txt 内容变化时重装，避免每次启动都跑 pip
  local want have=""
  want=$(shasum -a 256 "$req" | awk '{print $1}')
  [ -f "$stamp" ] && have=$(cat "$stamp")
  if [ "$want" != "$have" ]; then
    echo "安装/更新后端依赖（requirements.txt 已变化）..." >&2
    "$venv_py" -m pip install -q -r "$req" || return 1
    echo "$want" > "$stamp"
  fi

  printf '%s\n' "$venv_py"
}

ensure_modern_node() {
  local min_major=21
  local major=""

  if command -v node >/dev/null 2>&1; then
    major=$(node --version 2>/dev/null | sed -E 's/^v([0-9]+).*/\1/')
    if [ -n "$major" ] && [ "$major" -ge "$min_major" ] 2>/dev/null; then
      return 0
    fi
  fi

  # PATH 里的 node 太旧时，依次尝试 nvm 安装过的版本
  local bindir
  for bindir in "$HOME"/.nvm/versions/node/v*/bin; do
    [ -x "$bindir/node" ] || continue
    major=$("$bindir/node" --version 2>/dev/null | sed -E 's/^v([0-9]+).*/\1/')
    if [ -n "$major" ] && [ "$major" -ge "$min_major" ] 2>/dev/null; then
      PATH="$bindir:$PATH"
      export PATH
      return 0
    fi
  done

  echo "错误：前端验证需要 Node >= $min_major（node --test 的 glob 参数依赖它）。" >&2
  echo "当前 node：$(command -v node || echo '未安装')（$(node --version 2>/dev/null || echo '未知版本')）" >&2
  echo "请安装新版 Node 后重试，例如：nvm install 24" >&2
  return 1
}
