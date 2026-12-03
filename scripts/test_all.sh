#!/usr/bin/env bash
# ONE command for both test suites of the one repository (2026-12-01):
#   1. the Stack's suite (tests/), from the repository root;
#   2. the bridge's suite, from bridge/ (it has its own conftest.py, which must
#      be the root conftest of its run, so it cannot share one pytest run).
#
#   make test-all            (or: scripts/test_all.sh [extra pytest args])
#
# Both runs put THIS checkout's src/ and clients/ (and bridge/) first on
# PYTHONPATH, so they test the code in front of you and never an editable
# install of another checkout that a venv's .pth file may point at.
#
# The interpreter: $PYTHON if set, else ./venv/bin/python, else python3.
# Exit status: non-zero when either suite fails; both always run, so one
# failure does not hide the other's result.

set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
if [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
elif [ -x "$REPO/venv/bin/python" ]; then
  PY="$REPO/venv/bin/python"
else
  PY="python3"
fi

echo "== Stack suite (tests/) =="
(cd "$REPO" && PYTHONPATH="$REPO/src:$REPO/clients" "$PY" -m pytest -q -p no:cacheprovider tests/ "$@")
stack_status=$?

echo "== Bridge suite (bridge/) =="
(cd "$REPO/bridge" && PYTHONPATH="$REPO/src:$REPO/clients:$REPO/bridge" "$PY" -m pytest -q -p no:cacheprovider "$@")
bridge_status=$?

echo "Stack suite exit $stack_status, bridge suite exit $bridge_status"
if [ "$stack_status" -ne 0 ] || [ "$bridge_status" -ne 0 ]; then
  exit 1
fi
echo "both suites passed"
