#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
source "$ROOT_DIR/scripts/_env.sh"

BACKEND_PY="$(ensure_backend_python)"
ensure_modern_node

run_step() {
  printf '\n[%s]\n' "$1"
  shift
  "$@"
}

run_step "Backend compile" "$BACKEND_PY" -m compileall -q -x '(^|/)(venv|\.venv|__pycache__)(/|$)' backend
run_step "Backend tests" "$ROOT_DIR/scripts/test_backend.sh"
run_step "Frontend lint, test, build" npm --prefix frontend run verify
run_step "Collector userscript tests" node --test tools/userscripts/xhs-note-collector.test.cjs
run_step "Git whitespace check" git diff --check

printf '\nAll verification steps passed.\n'
