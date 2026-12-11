"""No path and no id in the door's own refusal (a build ruling after round 1).

When the guard cannot certify a read, the caller gets a fixed sentence with no
path, no id and no exception text; the detail goes to the server log only (one
line, class and message), and the audit row gets a fixed outcome word. In
process, on a temporary root, the bridge stubbed; no record is read.
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

PATH = "/Users/someone/.sovereign/chronicle/insights/private-domain/shard-zq.jsonl"
CID12 = "a3f9c2e81b7d"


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
    calls = []

    async def stub_bridge(name, arguments):
        calls.append(name)
        return {"ok": True, "result": {"stub": True}}

    async def schemas():
        return {"recall_insights": {"type": "object", "properties": {"query": {}}}}

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", stub_bridge)
    monkeypatch.setattr(mcp_http, "_published_schemas", schemas)
    return {"root": root, "m": mcp_http, "calls": calls}


def _call(m, name, args):
    async def run():
        tok = m._current_grant.set({"family_id": "fam-rb", "client_id": "c"})
        try:
            res = await m.gemini_call_tool(name, dict(args))
            return False, "\n".join(c.text for c in res)
        except m.DoorRefusal as exc:
            return True, str(exc)
        finally:
            m._current_grant.reset(tok)

    return asyncio.run(run())


def _rows(root):
    p = root / "gemini_bridge" / "audit" / "door_calls.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def _index_raises(m, monkeypatch):
    def boom():
        raise m.guard.ProtectedIndexUnreadable(f"cannot read {PATH} for claim {CID12}")

    monkeypatch.setattr(m.guard, "load_protected_index", boom)


def _bodies_raise(m, monkeypatch):
    monkeypatch.setattr(
        m.guard,
        "load_protected_index",
        lambda: m.guard.ProtectedIndex(frozenset({CID12 + "0" * 52}), frozenset()),
    )

    def boom(index):
        raise m.guard.ProtectedBodiesUnavailable(
            f"a chronicle shard could not be read (shard-zq.jsonl: [Errno 13] {PATH}); "
            f"no chronicle entry resolves to designated claim {CID12}"
        )

    monkeypatch.setattr(m.guard, "load_protected_bodies", boom)


def _stakes_raise(m, monkeypatch):
    monkeypatch.setattr(
        m.guard,
        "load_protected_index",
        lambda: m.guard.ProtectedIndex(frozenset(), frozenset({CID12 + "1" * 52})),
    )
    monkeypatch.setattr(m.guard, "load_protected_bodies", lambda index: ())

    def boom(index):
        raise m.guard.ProtectedBodiesUnavailable(
            f"the stakes archive {CID12} could not be read (OSError at {PATH})"
        )

    monkeypatch.setattr(m.guard, "load_protected_stakes", boom)


@pytest.mark.parametrize("make", [_index_raises, _bodies_raise, _stakes_raise])
def test_the_caller_sees_a_fixed_sentence_and_the_log_has_the_detail(
    door, monkeypatch, caplog, make
):
    m = door["m"]
    make(m, monkeypatch)
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.mcp_http"):
        refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused
    assert text == m.PROTECTED_UNCERTIFIED_REFUSAL
    assert PATH not in text and CID12 not in text and "Errno" not in text
    assert "Protected" not in text  # no exception class name
    lines = [r.getMessage() for r in caplog.records if PATH in r.getMessage()]
    assert len(lines) == 1, [r.getMessage() for r in caplog.records]
    assert CID12 in lines[0] and "Protected" in lines[0]  # class and message, server side
    assert door["calls"] == []
    rows = _rows(door["root"])
    assert len(rows) == 1
    assert rows[0]["outcome"] == m.OUTCOME_UNCERTIFIED == "refused_uncertified"
