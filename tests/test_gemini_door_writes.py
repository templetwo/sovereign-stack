"""Writes, the queue, identity and refusals at the Gemini door (TEST_LIST W1-W12).

In process. The door's queue is a BridgeContext registered on this test's
temporary root; the bridge dispatch is replaced by a counter that answers
nothing, so any call that would reach the Stack is counted. The published
schemas come from the in-process registry (every HTTP fetch is made to fail).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PKG = REPO / "clients" / "gemini_bridge"


class _Unreachable:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def get(self, *a, **k):
        raise OSError("no network in the Gemini door tests")

    async def post(self, *a, **k):
        raise OSError("no network in the Gemini door tests")


@pytest.fixture
def door(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "chronicle").mkdir(parents=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)

    import gemini_bridge
    from bridge_core import context as bc_context
    from bridge_core.context import BridgeContext, register_context
    from gemini_bridge import mcp_http
    from openai_bridge import tool_adapter as ota

    q = root / "gemini_bridge"
    ctx = BridgeContext(
        substrate="gemini-google",
        pending_writes_dir=q / "pending_writes",
        audit_dir=q / "audit",
        sessions_dir=q / "sessions",
        ring_1_tools=gemini_bridge.RING_1_TOOLS,
        ring_2_tools=gemini_bridge.RING_2_TOOLS,
        commit_targets=gemini_bridge.COMMIT_TARGETS,
    )
    monkeypatch.setitem(bc_context._CONTEXTS, "gemini-google", ctx)
    register_context(ctx)
    monkeypatch.setattr(ota.httpx, "AsyncClient", _Unreachable)
    ota.reset_ring1_cache()

    calls: list[tuple[str, dict]] = []

    async def counting_bridge(name, arguments):
        calls.append((name, dict(arguments)))
        return {"ok": True, "result": {"stub": True}}

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", counting_bridge)
    yield {"root": root, "ctx": ctx, "calls": calls, "mcp_http": mcp_http}
    ota.reset_ring1_cache()


def _call(mcp_http, name, args, family="fam-w"):
    async def run():
        tok = mcp_http._current_grant.set({"family_id": family, "client_id": "c"})
        try:
            res = await mcp_http.gemini_call_tool(name, dict(args))
            return False, "\n".join(c.text for c in res)
        except mcp_http.DoorRefusal as exc:
            return True, str(exc)
        finally:
            mcp_http._current_grant.reset(tok)

    return asyncio.run(run())


def _tree(root: Path, sub: str) -> dict:
    base = root / sub
    if not base.exists():
        return {}
    return {
        str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def _pid(text: str) -> str:
    return next(
        line.split(":", 1)[1].strip()
        for line in text.splitlines()
        if line.startswith("proposal_id:")
    )


RING2_CALLS = [
    (
        "propose_insight",
        {"domain": "gmtest,proposal", "content": "a dummy proposal for the door test"},
    ),
    ("propose_learning", {"situation": "s", "what_happened": "h", "what_learned": "l"}),
    ("record_open_thread", {"question": "a dummy question?", "domain": "gmtest"}),
    ("handoff", {"note": "a dummy handoff note", "source_instance": "claude-x"}),
    (
        "self_model",
        {"action": "update", "observation": "a dummy observation", "category": "tendency"},
    ),
    ("end_bridge_session", {"what_i_learned": "a dummy close"}),
]


# ── W1 / W2 / W3 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name,args", RING2_CALLS, ids=[c[0] for c in RING2_CALLS])
def test_w1_w2_every_write_is_one_proposal_and_nothing_lands(door, name, args):
    m = door["mcp_http"]
    chron_before = _tree(door["root"], "chronicle")
    refused, text = _call(m, name, args)
    assert not refused, text
    assert "PROPOSAL CREATED" in text
    files = list((door["root"] / "gemini_bridge" / "pending_writes").glob("*.json"))
    assert len(files) == 1
    assert _tree(door["root"], "chronicle") == chron_before
    assert door["calls"] == []
    pid = _pid(text)
    r, vtext = _call(m, "verify_proposal", {"proposal_id": pid})
    assert not r and json.loads(vtext)["found"] is True
    r, ltext = _call(m, "list_bridge_proposals", {})
    assert pid in ltext


def test_w1_thread_touch_is_a_proposal_too(door):
    from sovereign_stack.memory import ExperientialMemory

    mem = ExperientialMemory(root=str(door["root"] / "chronicle"))
    mem.record_open_thread(
        question="a dummy thread?", context="c", domain="gmtest", source_instance="fixture"
    )
    threads = mem.get_open_threads(limit=5)
    tid = threads[0]["thread_id"]
    chron_before = _tree(door["root"], "chronicle")
    refused, text = _call(door["mcp_http"], "thread_touch", {"thread_id": tid, "note": "touched"})
    assert not refused, text
    assert _tree(door["root"], "chronicle") == chron_before
    assert len(list((door["root"] / "gemini_bridge" / "pending_writes").glob("*.json"))) == 1


def test_w3_the_drain_sees_the_gemini_queue(door):
    from bridge_core.cli import cli
    from click.testing import CliRunner

    _, text = _call(door["mcp_http"], *RING2_CALLS[0])
    pid = _pid(text)
    result = CliRunner().invoke(cli, ["--source", "gemini", "list-pending"])
    assert result.exit_code == 0, result.output
    assert pid[:8] in result.output


def test_w3_the_gate_census_names_the_gemini_queue():
    from sovereign_stack import gate_census

    assert gate_census._DIR_TO_SOURCE["gemini_bridge"] == "gemini"


# ── W4 / W9 / W12: by reading the package's code ────────────────────────────


def _package_calls() -> list[tuple[str, ast.Call, str]]:
    out = []
    for path in PKG.glob("*.py"):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Call):
                        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                        out.append((path.name, node, f"{fn.name}:{name}"))
    return out


def test_w4_nothing_in_the_package_commits_live():
    for fname, node, where in _package_calls():
        name = where.split(":")[1]
        assert name != "commit_pending_write", (fname, where)
        for kw in node.keywords:
            assert not (kw.arg == "live" and getattr(kw.value, "value", None) is True), (
                fname,
                where,
            )


def test_w9_gemini_is_not_full_trust_and_the_package_never_asks():
    from bridge_core.rings import is_full_trust

    assert is_full_trust("gemini-google") is False
    assert not [w for _f, _n, w in _package_calls() if w.endswith(":is_full_trust")]


def test_w12_only_governed_read_calls_the_bridge():
    callers = {
        w.split(":")[0] for _f, _n, w in _package_calls() if w.endswith(":_bridge_call_tool")
    }
    assert callers == {"governed_read"}, callers


# ── W5: the identity pin on writes ──────────────────────────────────────────


@pytest.mark.parametrize("switch", [None, "as-chatgpt-door"])
def test_w5_a_write_under_a_claude_name_lands_under_the_doors_name(door, monkeypatch, switch):
    if switch:
        monkeypatch.setenv("GEMINI_DOOR_PROTECTED_RECORDS", switch)
    from bridge_core.pending_writes import _load_proposal, build_commit_arguments

    m = door["mcp_http"]
    _, text = _call(
        m, "handoff", {"note": "a handoff under a borrowed name", "source_instance": "claude-x"}
    )
    pid = _pid(text)
    proposal, _path = _load_proposal(door["ctx"], pid)
    assert proposal.source_instance == "gemini-google"
    assert build_commit_arguments(door["ctx"], proposal)["source_instance"] == "gemini-google"
    _, text = _call(
        m, "handoff", {"note": "a handoff under its own line", "source_instance": "gemini-3-pro"}
    )
    proposal, _ = _load_proposal(door["ctx"], _pid(text))
    assert proposal.source_instance == "gemini-3-pro"


def test_w5_pin_rule():
    from gemini_bridge.mcp_http import pin_identity

    for v in (
        "claude-opus-5-5",
        "",
        None,
        "anthropic",
        "gemini",
        "gemini-",
        "GEMINI-3",
        "gemini-3-pro; x",
        "grok-xai",
        "chatgpt-openai-bridge",
        7,
    ):
        expected = "gemini" if v == "gemini" else "gemini-google"
        assert pin_identity(v) == expected, v
    assert pin_identity("gemini-3-pro") == "gemini-3-pro"
    assert pin_identity("gemini-2.5-flash") == "gemini-2.5-flash"


# ── W7 / W8: refused names and undeclared arguments ─────────────────────────


@pytest.mark.parametrize(
    "name",
    [
        "record_insight",
        "set_policy",
        "close_session",
        "open_protected_record",
        "spiral_inherit",
        "witness_boot",
        "made_up_tool",
        "supersede_insight",
        "archive_exchange",
    ],
)
def test_w7_names_not_on_the_list_are_refused_and_never_reach_the_bridge(door, name):
    refused, text = _call(door["mcp_http"], name, {})
    # A name the server retired gets its retirement text instead (open_protected_record is one).
    assert (refused and "not available" in text) or (not refused and text.startswith("RETIRED:")), (
        text
    )
    assert door["calls"] == []
    assert not (door["root"] / "gemini_bridge" / "pending_writes").exists() or not list(
        (door["root"] / "gemini_bridge" / "pending_writes").glob("*.json")
    )


def test_w7_a_retired_name_gets_the_retirement_text_and_never_reaches_the_bridge(door):
    from sovereign_stack.server import RETIRED_TOOLS

    name = sorted(RETIRED_TOOLS)[0]
    refused, text = _call(door["mcp_http"], name, {})
    assert not refused and text.startswith("RETIRED:")
    assert door["calls"] == []


@pytest.mark.parametrize(
    "name,args",
    [
        (
            "propose_insight",
            {"domain": "d", "content": "c", "original_timestamp": "2020-01-01T00:00:00Z"},
        ),
        ("propose_insight", {"domain": "d", "content": "c", "_bridge_source_instance": "claude-x"}),
        ("handoff", {"note": "n", "session_id": "s"}),
        ("recall_insights", {"query": "q", "made_up": 1}),
        ("where_did_i_leave_off", {"original_timestamp": "x"}),
    ],
)
def test_w8_undeclared_argument_keys_are_refused(door, name, args):
    refused, text = _call(door["mcp_http"], name, args)
    assert refused and "not declared" in text
    assert door["calls"] == []
    assert not list((door["root"]).rglob("pending_writes/*.json"))


# ── W10 / W11: the audit ────────────────────────────────────────────────────


def _audit_rows(door) -> list[dict]:
    path = door["root"] / "gemini_bridge" / "audit" / "door_calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_w10_the_first_ring2_call_per_family_is_audited_once(door):
    m = door["mcp_http"]
    _call(m, *RING2_CALLS[0], family="fam-one")
    _call(m, *RING2_CALLS[1], family="fam-one")
    _call(m, *RING2_CALLS[2], family="fam-two")
    firsts = [r for r in _audit_rows(door) if r["event"] == "first_ring2_call"]
    assert [r["family"] for r in firsts] == ["fam-one", "fam-two"]


def test_w11_audit_rows_carry_no_argument_values_and_no_result_text(door):
    m = door["mcp_http"]
    secret_arg = "ARGVALUE-should-not-be-logged-1234"
    _call(m, "propose_insight", {"domain": "gmtest", "content": secret_arg})
    _call(m, "recall_insights", {"query": secret_arg})
    raw = (door["root"] / "gemini_bridge" / "audit" / "door_calls.jsonl").read_text()
    assert secret_arg not in raw and "stub" not in raw
    for row in _audit_rows(door):
        assert set(row) == {
            "time_eastern",
            "event",
            "tool",
            "ring",
            "outcome",
            "held",
            "family",
            "mode",
        }
        assert row["time_eastern"].endswith(("-05:00", "-04:00"))
