"""What reaches the SERVER LOG when the door cannot certify a read (HQ's
correction to ruling R-B, 2026-12-07).

After dispatch (filtering, redacting, serializing the fetched response, the
last look) a log line may carry the tool name, the exception's class name and
a length, never the exception's message: an arbitrary exception's message can
quote the response, which may hold the very text being held back. Before
dispatch, class and message are logged only for the guard's own typed
refusals; any other exception logs its class name only. The caller's text is a
fixed sentence and the audit outcome a fixed word in every case.

In process, temporary root, the bridge stubbed, dummy text only.
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

CANARY = "CANARY-LOGSAFE-zq81 the held-back words a renderer might quote"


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
        return {"ok": True, "result": {"text": f"a fetched response quoting {CANARY}"}}

    async def schemas():
        return {"recall_insights": {"type": "object", "properties": {"query": {}}}}

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", stub_bridge)
    monkeypatch.setattr(mcp_http, "_published_schemas", schemas)
    return {"root": root, "m": mcp_http, "calls": calls}


def _call(m, name, args):
    async def run():
        tok = m._current_grant.set({"family_id": "fam-log", "client_id": "c"})
        try:
            res = await m.gemini_call_tool(name, dict(args))
            return False, "\n".join(c.text for c in res)
        except m.DoorRefusal as exc:
            return True, str(exc)
        finally:
            m._current_grant.reset(tok)

    return asyncio.run(run())


def _audit_text(root) -> str:
    p = root / "gemini_bridge" / "audit"
    return "".join(f.read_text() for f in p.rglob("*") if f.is_file()) if p.exists() else ""


def _log_text(caplog) -> str:
    out = []
    for r in caplog.records:
        out.append(r.getMessage())
        if r.exc_info:
            out.append(logging.Formatter().formatException(r.exc_info))
        if r.exc_text:
            out.append(r.exc_text)
    return "\n".join(out)


def _designate_one(m, monkeypatch):
    monkeypatch.setattr(
        m.guard,
        "load_protected_index",
        lambda: m.guard.ProtectedIndex(frozenset({"d" * 64}), frozenset()),
    )
    monkeypatch.setattr(
        m.guard, "load_protected_bodies", lambda index: ("a dummy designated body zq81 text",)
    )
    monkeypatch.setattr(m.guard, "load_protected_stakes", lambda index: ())


def _filter_raises(m, monkeypatch):
    def boom(payload, index):
        raise ValueError(f"could not walk {payload!r} near {CANARY}")

    monkeypatch.setattr(m.guard, "filter_protected", boom)


def _redact_raises(m, monkeypatch):
    def boom(payload, bodies):
        raise KeyError(CANARY)

    monkeypatch.setattr(m.guard, "redact_protected_text", boom)


def _last_look_raises(m, monkeypatch):
    _designate_one(m, monkeypatch)

    def boom(text, searched):
        raise RuntimeError(f"look failed on {text[:200]}")

    monkeypatch.setattr(m, "_last_look_finds_protected", boom)


def _serialize_raises(m, monkeypatch):
    def boom(result):
        raise TypeError(f"cannot serialize {result!r}")

    monkeypatch.setattr(m, "_serialize", boom)


@pytest.mark.parametrize(
    "make", [_filter_raises, _redact_raises, _last_look_raises, _serialize_raises]
)
def test_after_dispatch_no_canary_in_log_caller_text_or_audit(door, monkeypatch, caplog, make):
    m = door["m"]
    make(m, monkeypatch)
    with caplog.at_level(logging.DEBUG):
        refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused
    assert door["calls"] == ["recall_insights"]  # it really was fetched
    assert CANARY not in text and "zq81" not in text
    assert text.startswith(m.DOOR_FIXED_REFUSAL)
    logs = _log_text(caplog)
    assert "zq81" not in logs, logs
    assert "recall_insights" in logs  # a line was written, naming the tool
    audit = _audit_text(door["root"])
    assert "zq81" not in audit
    rows = [json.loads(x) for x in audit.splitlines() if x.strip()]
    assert len(rows) == 1 and rows[0]["outcome"] in (
        "refused_uncertified",
        "withheld_last_look",
        "failed",
    )


def test_before_dispatch_a_guard_refusal_still_logs_its_message(door, monkeypatch, caplog):
    m = door["m"]
    monkeypatch.setattr(
        m.guard,
        "load_protected_index",
        lambda: m.guard.ProtectedIndex(frozenset({"e" * 64}), frozenset()),
    )

    def boom(index):
        raise m.guard.ProtectedBodiesUnavailable(
            "no chronicle entry resolves to designated claim eeeeeeeeeeee"
        )

    monkeypatch.setattr(m.guard, "load_protected_bodies", boom)
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.mcp_http"):
        refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused and text == m.PROTECTED_UNCERTIFIED_REFUSAL
    logs = _log_text(caplog)
    assert "ProtectedBodiesUnavailable" in logs and "eeeeeeeeeeee" in logs
    assert door["calls"] == []


def test_before_dispatch_any_other_exception_logs_its_class_only(door, monkeypatch, caplog):
    m = door["m"]
    monkeypatch.setattr(
        m.guard,
        "load_protected_index",
        lambda: m.guard.ProtectedIndex(frozenset({"e" * 64}), frozenset()),
    )

    def boom(index):
        raise PermissionError(f"[Errno 13] {CANARY}")

    monkeypatch.setattr(m.guard, "load_protected_bodies", boom)
    with caplog.at_level(logging.DEBUG):
        refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused and "zq81" not in text
    logs = _log_text(caplog)
    assert "PermissionError" in logs and "zq81" not in logs, logs
    assert "zq81" not in _audit_text(door["root"])
    assert door["calls"] == []
