#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
source "$ROOT_DIR/scripts/_env.sh"

BACKEND_PY="$(ensure_backend_python)"
# Test processes must not inherit the active real database runtime record.
TEST_RUNTIME_DIR="$(mktemp -d -t fupan-test-runtime)"
trap 'rmdir "$TEST_RUNTIME_DIR"' EXIT
export FUPAN_RUNTIME_FILE="$TEST_RUNTIME_DIR/unused-runtime.json"
unset FUPAN_APPLICATION_MODE
PYTHONPATH=backend "$BACKEND_PY" -m unittest discover -s backend/tests -t backend/tests -p 'test_*.py'
# The quality gate reuses test cases, so it needs the tests folder on the path too.
PYTHONPATH=backend:backend/tests "$BACKEND_PY" backend/verify_analysis_quality_gate.py
