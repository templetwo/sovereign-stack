"""Can a test write `ring2_capability_failed` by `probe/grok-xai` to the live
Grok audit file? (H4, asked 2026-12-01 after such a line appeared during two
suite runs.)

Answered from the code: the only writer of that event with that actor is the
background task inside `grok_bridge.mcp_filtered.handle_grok_sse`, armed only
when PROBE_ON_CONNECT=true at import (default false) and only after a caller
passed the Grok door's bearer check. No test calls that handler or routes a
request to /grok/sse. These tests pin the two facts that make a test write
impossible in this suite, so a change to either is seen.
"""

from __future__ import annotations

import ast
import os
import pwd
from pathlib import Path

REAL_LIVE = (Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sovereign").resolve()
CLIENTS = Path(__file__).resolve().parent.parent / "clients"


def test_the_grok_audit_file_is_off_the_live_store_in_the_suite():
    from grok_bridge import GROK_CONTEXT

    assert not str(GROK_CONTEXT.audit_dir.resolve()).startswith(str(REAL_LIVE))
    assert not str(GROK_CONTEXT.audit_log_path.resolve()).startswith(str(REAL_LIVE))


def test_the_probe_is_off_in_the_suite():
    from grok_bridge import mcp_filtered

    assert mcp_filtered._PROBE_ON_CONNECT is False


def test_the_probe_actor_is_written_from_one_function_only():
    """Every call that passes actor=f"probe/{SUBSTRATE}" sits inside
    handle_grok_sse. A second writer would need its own answer to H4."""
    sites = []
    for path in sorted(CLIENTS.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.keyword)
                    and node.arg == "actor"
                    and isinstance(node.value, ast.JoinedStr)
                    and ast.unparse(node.value).startswith("f'probe/")
                ):
                    sites.append((path.relative_to(CLIENTS).as_posix(), fn.name))
    outer = {s for s in sites if s[1] == "handle_grok_sse"}
    assert outer == {("grok_bridge/mcp_filtered.py", "handle_grok_sse")}, sites
    # Nested functions inside it are walked too; nothing outside it.
    assert {s[0] for s in sites} == {"grok_bridge/mcp_filtered.py"}, sites
    assert all(name in {"handle_grok_sse", "_run_probe_in_background"} for _, name in sites), sites
