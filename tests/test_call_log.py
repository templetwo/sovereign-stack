"""The server's call log: every tool by name, which seat called, never an argument.

Version 2, 2026-12-02 (the plan's "Fewer tools": fix the count itself). The
count that decided which tools to retire was read from a log that leaves six
names out on purpose (server._NAPE_AUTOHOOK_EXCLUDE), so it could not tell a
tool nobody wants from a tool nobody can reach, and it did not say who called.
These tests hold the new log to: every call through handle_tool, excluded
names included, gets exactly one line; the line carries the tool's name and
the caller's seat; and no argument, result or error text is ever in it.

Every value here is made up, and the log is rooted in a temporary folder.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

import pytest

from sovereign_stack import server
from sovereign_stack.call_log import CallLog
from sovereign_stack.dispatch_context import reset_caller_seat, set_caller_seat
from tests.test_nape_autohook import _isolated_server

# A value no tool would echo by chance, passed as an argument to prove that
# arguments never reach the log.
CANARY = "velvet-spoon-canary-0451"


@pytest.fixture
def log(tmp_path, monkeypatch):
    """The server's call log, rooted in tmp_path, with an isolated server.

    raising=False so that on a server with no call log at all (the base
    commit) the tests fail on the missing lines, which is the behaviour under
    test, rather than on the fixture."""
    monkeypatch.setattr(server, "call_log", CallLog(root=tmp_path), raising=False)
    with _isolated_server("call-log-test"):
        yield tmp_path / "calls" / "calls.jsonl"


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _call(name: str, arguments: dict, seat: str | None = None):
    token = set_caller_seat(seat) if seat else None
    try:
        return asyncio.run(server.handle_tool(name, arguments))
    finally:
        if token is not None:
            reset_caller_seat(token)


def test_a_call_logs_the_name_and_the_seat_and_no_argument(log):
    _call("spiral_status", {"made_up": CANARY}, seat="seat:fixture-seat")
    (line,) = _lines(log)
    assert set(line) == {"timestamp", "tool", "seat", "outcome"}
    assert line["tool"] == "spiral_status"
    assert line["seat"] == "fixture-seat"
    assert line["outcome"] == "ok"
    assert CANARY not in log.read_text()


@pytest.mark.parametrize("name", sorted(server._NAPE_AUTOHOOK_EXCLUDE - set(server.RETIRED_TOOLS)))
def test_the_names_nape_leaves_out_are_logged(log, name):
    """The point of the log: my_toolkit, start_here, nape_ack and nape_summary
    are left out of Nape's observations on purpose, and appear here."""
    # nape_ack without an id refuses; the call is still logged
    with contextlib.suppress(Exception):
        _call(name, {})
    (line,) = _lines(log)
    assert line["tool"] == name


def test_no_seat_is_null_never_a_placeholder(log):
    _call("spiral_status", {})
    (line,) = _lines(log)
    assert line["seat"] is None
    assert "unknown" not in log.read_text()


def test_a_refused_retired_call_is_logged_as_an_error_with_no_error_text(log):
    with pytest.raises(ValueError):
        _call("recall_reflections", {"query": CANARY})
    (line,) = _lines(log)
    assert line == {
        "timestamp": line["timestamp"],
        "tool": "recall_reflections",
        "seat": None,
        "outcome": "error",
    }
    assert "retired" not in log.read_text()
    assert CANARY not in log.read_text()


def test_a_name_the_server_never_registered_is_not_written(log):
    with pytest.raises(ValueError):
        _call(f"made_up_tool_{CANARY}", {})
    (line,) = _lines(log)
    assert line["tool"] is None and line["outcome"] == "error"
    assert CANARY not in log.read_text()


def test_one_line_per_call(log):
    for _ in range(3):
        _call("spiral_status", {})
    assert [x["tool"] for x in _lines(log)] == ["spiral_status"] * 3


def test_a_failed_write_does_not_fail_the_call(log, monkeypatch, caplog):
    def _broken(**_kwargs):
        raise OSError("disk full (made up)")

    monkeypatch.setattr(server.call_log, "record", _broken)
    result = _call("spiral_status", {})
    assert result and "phase" in result[0].text.lower()
    assert any("call log" in r.getMessage() for r in caplog.records)


def test_a_live_store_refusal_is_not_swallowed(monkeypatch):
    """Under pytest a log aimed at the live store refuses, and that refusal
    reaches the test instead of being logged away."""
    from sovereign_stack import live_store_guard

    def _refuse(**_kwargs):
        raise live_store_guard.LiveStoreWriteRefused(Path("/made/up"), "calls", "t")

    monkeypatch.setattr(server.call_log, "record", _refuse)
    with pytest.raises(live_store_guard.LiveStoreWriteRefused):
        server._log_call("spiral_status", None, "ok")


def test_the_writer_refuses_an_outcome_it_does_not_know(tmp_path):
    with pytest.raises(ValueError, match="outcome must be one of"):
        CallLog(root=tmp_path).record(tool="spiral_status", seat=None, outcome="maybe")
