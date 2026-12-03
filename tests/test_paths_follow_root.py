"""Every connector's and the bridge's files follow the Stack's root.

Version 2 (2026-12-02). Before this build the connectors
(clients/) and the bridge (bridge/) built their queues, audit chains, token and
approval stores and logs under the home folder, so a Stack started with
SOVEREIGN_ROOT pointing elsewhere still wrote into ~/.sovereign. Now each one
asks the Stack's own rule (SOVEREIGN_ROOT when set and not empty, else
~/.sovereign: provenance.default_sovereign_root).

Each check runs in a fresh interpreter, because most of these paths are bound
when a module is imported, and the suite's own process imported them long ago.
The child gets a made-up HOME and (for the non-default case) a made-up root;
nothing here names or opens a real folder.

STORES is the table of every store, written as the path it had under the home
folder BEFORE this build, relative to ~/.sovereign. Under the default root
each must resolve to exactly HOME/.sovereign/<that path> (the owner's machine
sees no change); under another root, to ROOT/<that path>.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

WT = Path(__file__).resolve().parents[1]

# (expression evaluated in the child, path under the root it must resolve to).
# The right-hand column is the old `Path.home() / ".sovereign" / ...` value of
# each, written out.
STORES: list[tuple[str, str]] = [
    # ChatGPT door (openai_bridge)
    ("openai_bridge.manifest.POLICY_PATH", "openai_bridge/openai_bridge_policy.yaml"),
    ("openai_bridge.manifest.RING_DEF_PATH", "openai_bridge/ring_definition.yaml"),
    ("openai_bridge.OPENAI_IDENTITY.audit_path", "openai_bridge/audit"),
    ("openai_bridge.OPENAI_IDENTITY.pending_writes_path", "openai_bridge/pending_writes"),
    ("openai_bridge.OPENAI_IDENTITY.sessions_path", "openai_bridge/sessions"),
    ("openai_bridge.cli.AUDIT_LOG", "openai_bridge/audit/audit.jsonl"),
    ("openai_bridge.hash_chain.AUDIT_DIR", "openai_bridge/audit"),
    ("openai_bridge.hash_chain.AUDIT_LOG", "openai_bridge/audit/audit.jsonl"),
    ("openai_bridge.audit.AUDIT_DIR", "openai_bridge/audit"),
    ("openai_bridge.audit.AUDIT_LOG", "openai_bridge/audit/audit.jsonl"),
    ("openai_bridge.oauth._CODES_DIR", "openai_bridge/oauth/codes"),
    ("openai_bridge.oauth._TOKENS_DIR", "openai_bridge/oauth/tokens"),
    ("openai_bridge.oauth._CLIENTS_FILE", "openai_bridge/oauth_clients.json"),
    ("openai_bridge.pending_writes._pending_dir()", "openai_bridge/pending_writes"),
    ("openai_bridge.mcp_filtered._SSE_TEST_KILL_SWITCH", "openai_bridge/sse_test_disabled"),
    # Grok door (grok_bridge)
    ("grok_bridge.manifest.POLICY_PATH", "grok_bridge/grok_bridge_policy.yaml"),
    ("grok_bridge.manifest.RING_DEF_PATH", "grok_bridge/ring_definition.yaml"),
    ("grok_bridge.GROK_IDENTITY.audit_path", "grok_bridge/audit"),
    ("grok_bridge.GROK_IDENTITY.pending_writes_path", "grok_bridge/pending_writes"),
    ("grok_bridge.GROK_IDENTITY.sessions_path", "grok_bridge/sessions"),
    ("grok_bridge.GROK_CONTEXT.pending_writes_dir", "grok_bridge/pending_writes"),
    ("grok_bridge.GROK_CONTEXT.audit_dir", "grok_bridge/audit"),
    ("grok_bridge.GROK_CONTEXT.sessions_dir", "grok_bridge/sessions"),
    ("grok_bridge.oauth._CODES_DIR", "grok_bridge/oauth/codes"),
    ("grok_bridge.oauth._TOKENS_DIR", "grok_bridge/oauth/tokens"),
    ("grok_bridge.oauth._CLIENTS_FILE", "grok_bridge/oauth_clients.json"),
    # Claude door (claude_bridge)
    ("claude_bridge.CLAUDE_IDENTITY.audit_path", "claude_bridge/audit"),
    ("claude_bridge.CLAUDE_IDENTITY.pending_writes_path", "claude_bridge/pending_writes"),
    ("claude_bridge.CLAUDE_IDENTITY.sessions_path", "claude_bridge/sessions"),
    ("claude_bridge.oauth._CODES_DIR", "claude_bridge/oauth/codes"),
    ("claude_bridge.oauth._TOKENS_DIR", "claude_bridge/oauth/tokens"),
    ("claude_bridge.oauth._REFRESH_DIR", "claude_bridge/oauth/refresh"),
    ("claude_bridge.oauth._APPROVALS_DIR", "claude_bridge/oauth/approvals"),
    ("claude_bridge.oauth._CLIENTS_FILE", "claude_bridge/oauth_clients.json"),
    ("claude_bridge.elevation._ELEV_DIR", "claude_bridge/elevations"),
    ("claude_bridge.elevation._AUDIT_LOG", "claude_bridge/audit/destructive_calls.jsonl"),
    # Antigravity connector
    (
        "antigravity_connector.bridge_setup.ANTIGRAVITY_IDENTITY.audit_path",
        "antigravity_connector/audit",
    ),
    (
        "antigravity_connector.bridge_setup.ANTIGRAVITY_IDENTITY.pending_writes_path",
        "antigravity_connector/pending_writes",
    ),
    (
        "antigravity_connector.bridge_setup.ANTIGRAVITY_CONTEXT.pending_writes_dir",
        "antigravity_connector/pending_writes",
    ),
    (
        "antigravity_connector.bridge_setup.ANTIGRAVITY_CONTEXT.audit_dir",
        "antigravity_connector/audit",
    ),
    (
        "antigravity_connector.bridge_setup.ANTIGRAVITY_CONTEXT.sessions_dir",
        "antigravity_connector/sessions",
    ),
    ("antigravity_connector.sovereign_connector._default_sovereign_root()", ""),
    ("bridge_core.target_risk._sovereign_root(None)", ""),
    # The bridge
    ("bridge.COMMS_DIR", "comms"),
    ("bridge.SIGNAL_DIR", "signals"),
    ("bridge.LEGACY_LEDGER_FILE", "security/legacy_callers.json"),
    ("bridge._IDEM_PATH", "bridge/idempotency.json"),
    ("session_tokens.DB_PATH", "bridge/session_tokens.db"),
    ("session_tokens._owner_settings_path()", "owner.json"),
    ("bridge_config.SOVEREIGN_DIR", ""),
    ("bridge_config.CHRONICLE_DIR", "chronicle"),
    ("bridge_config.COMMS_DIR", "comms"),
    ("bridge_config.COMMS_INBOX", "comms_inbox.txt"),
    ("bridge_config.ACTION_QUEUE", "action_queue"),
    ("bridge_config.ACTION_LOG", "action_log.jsonl"),
    ("watchman_sweep.resolve_root(None)", ""),
    ("seat_identity.registry_path()", "hq/seats/registry.json"),
    ("seat_identity.seat_socket_path()", "hq/seats/sock/bridge.sock"),
    # The server's call log (the tool-surface build, 2026-12-02)
    ("sovereign_stack.server.call_log.path", "calls/calls.jsonl"),
]

# Importing the server writes other Stack files under HOME at import (outside
# clients/ and bridge/; known and left as they are), so the walk of HOME
# imports everything except the server and leaves its one store out.
_SERVER_STORE = "sovereign_stack.server.call_log.path"

_IMPORTS = [
    "openai_bridge",
    "openai_bridge.manifest",
    "openai_bridge.cli",
    "openai_bridge.audit",
    "openai_bridge.hash_chain",
    "openai_bridge.oauth",
    "openai_bridge.pending_writes",
    "openai_bridge.mcp_filtered",
    "grok_bridge",
    "grok_bridge.manifest",
    "grok_bridge.oauth",
    "claude_bridge",
    "claude_bridge.oauth",
    "claude_bridge.elevation",
    "antigravity_connector.bridge_setup",
    "antigravity_connector.sovereign_connector",
    "bridge_core.target_risk",
    "bridge",
    "session_tokens",
    "bridge_config",
    "comms_dispatcher",
    "watchman_sweep",
    "seat_identity",
]
_IMPORTS_WITH_SERVER = [*_IMPORTS, "sovereign_stack.server"]

# The child: import everything, report where each module came from and where
# each store resolves, then (when asked) make one real write through each of
# four stores that write lazily.
_CHILD = r"""
import importlib, json, sys
imports, stores, do_writes = json.loads(sys.argv[1])
mods = {}
for name in imports:
    mods[name] = importlib.import_module(name)
ns = {}
for name in imports:
    top = name.split(".")[0]
    ns[top] = sys.modules[top]
origins = {n: getattr(sys.modules[n], "__file__", "") for n in
           ("sovereign_stack", "bridge_core", "bridge", "openai_bridge", "watchman_sweep")}
# eval reads only the fixed expressions of STORES above, written in this file.
resolved = {expr: str(eval(expr, ns)) for expr, _ in stores}
if do_writes:
    import session_tokens, bridge
    from claude_bridge import elevation
    from openai_bridge import audit as oa
    session_tokens.mint(scope=["read"], ttl_hours=1, label="paths-test", source_instance="made-up-seat")
    bridge._idem_put("k", "made-up-principal", "made_up_tool", {"ok": True})
    elevation.audit("paths_test", note="made-up")
    oa.append_audit_event(oa.AuditEvent.PROPOSAL_CREATED, "made-up-proposal", "made-up-seat", {})
print(json.dumps({"origins": origins, "resolved": resolved}))
"""


def _run_child(
    tmp_path: Path,
    root: Path | str | None,
    do_writes: bool,
    imports: list[str] | None = None,
    stores: list[tuple[str, str]] | None = None,
) -> dict:
    """root None: SOVEREIGN_ROOT unset; "": set and empty; a path: that root."""
    imports = _IMPORTS_WITH_SERVER if imports is None else imports
    stores = STORES if stores is None else stores
    home = tmp_path / "home"
    home.mkdir()
    env_file = tmp_path / "bridge.env"
    env_file.write_text("")  # an empty credential file: no token is needed here
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "SOVEREIGN_BRIDGE_ENV_FILE": str(env_file),
        "T2HELIX_ROOT": str(tmp_path / "no-t2helix"),
        "PYTHONPATH": os.pathsep.join(
            str(WT / p) for p in ("src", "clients", "bridge", "bridge/watchman")
        ),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if root is not None:
        env["SOVEREIGN_ROOT"] = str(root)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, json.dumps([imports, stores, do_writes])],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    for name, origin in out["origins"].items():
        assert origin.startswith(str(WT)), f"{name} loaded from {origin}, not this tree"
    out["home"] = home
    return out


def _expected(base: Path, rel: str) -> str:
    return str(base / rel) if rel else str(base)


def test_default_root_every_store_resolves_where_it_did(tmp_path):
    """Under the default root (SOVEREIGN_ROOT unset) every store resolves to
    exactly the path it had before this build: HOME/.sovereign/<old path>."""
    out = _run_child(tmp_path, root=None, do_writes=False)
    base = out["home"] / ".sovereign"
    differs = {
        expr: (out["resolved"][expr], _expected(base, rel))
        for expr, rel in STORES
        if out["resolved"][expr] != _expected(base, rel)
    }
    assert differs == {}


def test_empty_root_reads_as_the_default_for_every_store(tmp_path):
    """SOVEREIGN_ROOT set but EMPTY means the default root, as the Stack's own
    rule reads it (provenance.default_sovereign_root), for every store."""
    out = _run_child(tmp_path, root="", do_writes=False)
    base = out["home"] / ".sovereign"
    differs = {
        expr: out["resolved"][expr]
        for expr, rel in STORES
        if out["resolved"][expr] != _expected(base, rel)
    }
    assert differs == {}


def test_other_root_every_store_resolves_under_it(tmp_path):
    root = tmp_path / "made-up-root"
    root.mkdir()
    out = _run_child(tmp_path, root=root, do_writes=False)
    differs = {
        expr: out["resolved"][expr]
        for expr, rel in STORES
        if out["resolved"][expr] != _expected(root, rel)
    }
    assert differs == {}


def test_other_root_leaves_the_home_folder_empty(tmp_path):
    """Import every connector and the bridge, then write through four stores
    that write lazily: nothing of the Stack appears under HOME."""
    root = tmp_path / "made-up-root"
    root.mkdir()
    out = _run_child(
        tmp_path,
        root=root,
        do_writes=True,
        imports=_IMPORTS,
        stores=[s for s in STORES if s[0] != _SERVER_STORE],
    )
    home = out["home"]
    in_home = sorted(str(p.relative_to(home)) for p in home.rglob("*"))
    assert in_home == []
    # and the writes did land, under the root
    for rel in (
        "bridge/session_tokens.db",
        "bridge/idempotency.json",
        "claude_bridge/audit/destructive_calls.jsonl",
        "openai_bridge/audit/audit.jsonl",
    ):
        assert (root / rel).is_file(), rel


@pytest.mark.parametrize("value", ["", None])
def test_seat_identity_root_follows_the_stack_rule(monkeypatch, tmp_path, value):
    """An empty SOVEREIGN_ROOT means the default, as the Stack's own rule
    reads it; before, seat_identity read it as the current folder."""
    sys.path.insert(0, str(WT / "bridge"))
    try:
        import seat_identity
    finally:
        sys.path.remove(str(WT / "bridge"))
    from sovereign_stack.provenance import default_sovereign_root

    if value is None:
        monkeypatch.delenv("SOVEREIGN_ROOT", raising=False)
    else:
        monkeypatch.setenv("SOVEREIGN_ROOT", value)
    assert seat_identity.sovereign_root() == default_sovereign_root()
