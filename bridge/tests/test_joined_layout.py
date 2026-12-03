"""The bridge finds the Stack beside it (the one-repository build, 2026-12-01).

Since the join the bridge lives in the Stack's repository, in `bridge/`. It
must import and serve with only that repository on its path and a temporary
home: no fixed home-folder path left in what it needs to import.

The check runs in a child process so the parent's sys.path (which pytest and
this suite's conftest have already shaped) cannot decide it. The child:
  * gets HOME and SOVEREIGN_ROOT in a fresh temporary folder, no model key,
    and no PYTHONPATH;
  * strips every sys.path entry from which sovereign_stack, bridge_core or
    bridge could be imported (an editable install's .pth line pointing at
    another checkout, for one), then puts ONLY the repository's `bridge/`
    folder first;
  * refuses every TCP/UDP connect before importing anything, so nothing can
    reach a live service;
  * imports bridge, serves GET /api/discover and GET /api/heartbeat through a
    TestClient (the app's lifespan is NOT run: it starts an sntp clock probe,
    which is network), and computes the runtime receipt (local git only).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent.parent
REPO = BRIDGE_DIR.parent

# LIMITS (set by the one-repository builder, 2026-12-01):
# CHILD_TIMEOUT_S: the child imports bridge and the Stack, serves two requests
#   and runs local git. Measured on an Apple-silicon Mac, 2026-12-01: this
#   whole file, two children, in 0.86 s. 120 s is far above that so a slow CI
#   runner never trips it; when reached, subprocess raises TimeoutExpired and
#   the test fails, naming the timeout.
CHILD_TIMEOUT_S = 120
# STDERR_TAIL_CHARS: how much of the child's stderr a failure message shows.
#   Chosen to hold one import traceback whole (the red run's
#   ModuleNotFoundError traceback, before the fix, fit inside it). Reached,
#   it shows only the last 4,000 characters.
STDERR_TAIL_CHARS = 4000
# SPARE_PORT: an unserved port above 20000 (the brief's rule for this build:
#   never 3434, 3435 or 8100). Nothing is reached on it; see the guard below.
SPARE_PORT = 29934

CHILD = r"""
import json, os, socket, sys, asyncio
repo, bridge_dir = sys.argv[1], sys.argv[2]
def _offers_this_code(p):
    # An entry from which sovereign_stack, bridge_core or bridge could be
    # imported (an editable install's .pth line, the cwd, anything else).
    p = p or "."
    return any(
        os.path.exists(os.path.join(p, *name))
        for name in (
            ("sovereign_stack", "__init__.py"),
            ("bridge_core", "__init__.py"),
            ("bridge.py",),
        )
    )
sys.path[:] = [p for p in sys.path if p and not _offers_this_code(p)]
sys.path.insert(0, bridge_dir)

import errno
REFUSED = []  # every TCP/UDP address a connect was attempted to, all refused
_orig = socket.socket.connect
def _guard(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        REFUSED.append(list(addr[:2]))
        raise ConnectionRefusedError(errno.ECONNREFUSED, "refused by test_joined_layout")
    return _orig(self, addr)
socket.socket.connect = _guard
_orig_ex = socket.socket.connect_ex
def _guard_ex(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        REFUSED.append(list(addr[:2]))
        return errno.ECONNREFUSED
    return _orig_ex(self, addr)
socket.socket.connect_ex = _guard_ex

import bridge
import sovereign_stack
from fastapi.testclient import TestClient
client = TestClient(bridge.app)
disc = client.get("/api/discover")
hb = client.get("/api/heartbeat")
asyncio.run(bridge._compute_runtime_receipt())
out = {
    "bridge": bridge.__file__,
    "sovereign_stack": sovereign_stack.__file__,
    "bridge_core": getattr(sys.modules.get("bridge_core"), "__file__", None),
    "sys_path_head": sys.path[:4],
    "discover_status": disc.status_code,
    "heartbeat_status": hb.status_code,
    "heartbeat_version": hb.json().get("version"),
    "source_commit": bridge.RUNTIME_RECEIPT.get("source_commit"),
    "bridge_commit": bridge.RUNTIME_RECEIPT.get("bridge_commit"),
    "source_repo": bridge.RUNTIME_RECEIPT.get("source_repo"),
    "mcp_sse_url": bridge.MCP_SSE_URL,
    "refused_connects": REFUSED,
}
print("RESULT " + json.dumps(out))
"""


def _run_child(tmp_path):
    home = tmp_path / "home"
    (home / "root").mkdir(parents=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONPATH", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY")
        and not k.startswith("SOVEREIGN_")
    }
    env.update(
        HOME=str(home),
        SOVEREIGN_ROOT=str(home / "root"),
        SCRIBE_BOOT_INJECT="off",
        SCRIBE_BOOT_GREETING="off",
        # The Stack's upstream, pointed at a spare port above 20000 nobody
        # serves, so even a guard that failed to fire could not reach the
        # owner's live service on 3434. The guard refuses it first anyway.
        MCP_SSE_URL=f"http://127.0.0.1:{SPARE_PORT}/sse",
    )
    proc = subprocess.run(
        [sys.executable, "-c", CHILD, str(REPO), str(BRIDGE_DIR)],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=CHILD_TIMEOUT_S,
    )
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    assert proc.returncode == 0 and lines, proc.stderr[-STDERR_TAIL_CHARS:]
    return json.loads(lines[-1][len("RESULT ") :])


def test_bridge_imports_and_serves_with_only_the_joined_repository(tmp_path):
    out = _run_child(tmp_path)
    print(json.dumps(out, indent=2))
    assert Path(out["bridge"]).resolve() == (BRIDGE_DIR / "bridge.py").resolve()
    assert Path(out["sovereign_stack"]).resolve().is_relative_to((REPO / "src").resolve())
    assert out["bridge_core"] is None or Path(out["bridge_core"]).resolve().is_relative_to(
        (REPO / "clients").resolve()
    )
    assert out["discover_status"] == 200
    assert out["heartbeat_status"] == 200
    assert out["heartbeat_version"] not in (None, "", "unknown")
    # The guard fired: the heartbeat's upstream call was refused, and nothing
    # was attempted toward the owner's live ports.
    assert out["mcp_sse_url"] == f"http://127.0.0.1:{SPARE_PORT}/sse"
    assert out["refused_connects"], "the socket guard never fired"
    assert not [a for a in out["refused_connects"] if a[1] in (3434, 3435, 8100)]


def test_bridge_commit_is_the_stacks_commit_in_one_repository(tmp_path):
    out = _run_child(tmp_path)
    assert out["source_commit"] and out["source_commit"] == out["bridge_commit"]
    assert Path(out["source_repo"]).resolve() == REPO.resolve()


def test_no_fixed_home_path_in_bridge_import_path():
    text = (BRIDGE_DIR / "bridge.py").read_text(encoding="utf-8")
    assert 'expanduser("~/sovereign-stack/src")' not in text
    assert "~/sovereign-stack/src" not in "".join(
        ln for ln in text.splitlines() if ln.strip().startswith("sys.path")
    )
