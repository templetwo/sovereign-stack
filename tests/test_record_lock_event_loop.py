"""No record write lock is ever waited for on the service's event loop.

The write lock (record_lock) waits up to WAIT_SECONDS for another PROCESS to
finish with a record file, with a blocking sleep. A tool handler that takes it
on the event loop would freeze every seat on the service for as long as a stuck
holder elsewhere kept the file. The July branch of this lock named the test it
lacked: drive every registered tool through the REAL dispatcher, hook the lock's
acquisition, and fail on any acquisition made while an event loop is running in
the acquiring thread. A test that called a writer directly would prove only
that ``asyncio.to_thread`` works; this one catches the class.

Each tool runs in the contract walker's hermetic environment (a fresh
temporary root, every singleton rebound there). The tools that write the record
get arguments that make them write; every other tool gets the walker's own
arguments, so a tool that writes by surprise is still caught. The write tools
must each be SEEN taking the lock, or the sweep would pass by never writing.
"""

from __future__ import annotations

import asyncio
import json
from unittest import mock

import pytest

from sovereign_stack import policies as policies_mod
from sovereign_stack import record_lock
from sovereign_stack import server as srv
from sovereign_stack.provenance import derive_claim_id
from tests import test_contract_walker as walker

# Tools that are not run here, each with its reason. The boot door is covered
# by its own test below, on the fixture the boot-door tests use.
NOT_SWEPT = {
    "where_did_i_leave_off": "covered by test_the_boot_door_signs_off_the_loop",
    "connectivity_status": "probes live service endpoints over the network",
}

# The tools that write a locked record file, and must be seen doing so. Not
# "handoff": a new handoff is a new file under a name no other process can know,
# so HandoffEngine.write takes no lock (the handler still runs it off the loop).
WRITERS = {
    "record_insight",
    "record_open_thread",
    "resolve_thread_by_id",
    "close_session",
    "thread_touch",
    "set_policy",
    "supersede_insight",
    "record_catch",
}


def _seed_ids(tmp_root) -> dict:
    """Ids the write tools need: a thread to resolve and two entries to link."""
    mem = srv.experiential
    mem.record_open_thread("a thread for the sweep to resolve", domain="sweep")
    shard = tmp_root / "chronicle" / "open_threads" / "sweep.jsonl"
    thread_id = json.loads(shard.read_text().splitlines()[0])["thread_id"]
    mem.record_insight(domain="sweep", content="older entry", session_id="sweep-seed")
    mem.record_insight(domain="sweep", content="newer entry", session_id="sweep-seed")
    rows = [
        json.loads(line)
        for line in (tmp_root / "chronicle" / "insights" / "sweep" / "sweep-seed.jsonl")
        .read_text()
        .splitlines()
    ]
    return {
        "thread_id": thread_id,
        "older": derive_claim_id(rows[0]),
        "newer": derive_claim_id(rows[1]),
    }


def _write_args(tool: str, tmp_root, ids: dict) -> dict | None:
    return {
        "record_insight": {"domain": "sweep", "content": "written by the event-loop sweep"},
        "record_open_thread": {"question": "a question from the sweep", "domain": "sweep"},
        "resolve_thread_by_id": {
            "thread_id": ids["thread_id"],
            "resolution": "resolved by the sweep",
            "source_instance": "sweep-seat",
        },
        "handoff": {"note": "sweep handoff", "source_instance": "sweep-seat"},
        "close_session": {
            "what_i_learned": "sweep close",
            "what_to_pick_up": "sweep pick-up",
            "source_instance": "sweep-seat",
        },
        "thread_touch": {
            "thread_id": ids["thread_id"],
            "note": "touched by the sweep",
            "instance_id": "sweep-seat",
        },
        "set_policy": {
            "statement": "a made-up policy for the sweep",
            "domain": "sweep",
            "set_by": "sweep-human",
        },
        "supersede_insight": {
            "predecessor_id": ids["older"],
            "successor_id": ids["newer"],
            "carry_forward_summary": "the older entry still says when it began",
            "by": "sweep-seat",
        },
    }.get(tool)


@pytest.fixture
def acquisitions(monkeypatch):
    """Record (tool, on_loop) for every real acquisition of a record lock."""
    seen: list[tuple[str, bool]] = []
    current = {"tool": None}
    real = record_lock._acquire

    def watched(lock_path, record_path):
        on_loop = asyncio._get_running_loop() is not None
        seen.append((current["tool"], on_loop))
        return real(lock_path, record_path)

    monkeypatch.setattr(record_lock, "_acquire", watched)
    return seen, current


def _tool_names() -> list[str]:
    return [t.name for t in asyncio.run(srv.list_tools())]


def test_no_registered_tool_takes_a_record_lock_on_the_event_loop(acquisitions):
    seen, current = acquisitions
    errors: dict[str, str] = {}
    for tool in _tool_names():
        if tool in NOT_SWEPT:
            continue
        with (
            walker._hermetic_env() as tmp_root,
            mock.patch.object(
                policies_mod, "DEFAULT_POLICIES_PATH", tmp_root / "policies" / "policies.jsonl"
            ),
        ):
            current["tool"] = None  # the seeding below runs off the loop, by design
            ids = _seed_ids(tmp_root)
            args = _write_args(tool, tmp_root, ids) or walker._args_for(tool, tmp_root)
            current["tool"] = tool
            try:
                asyncio.run(srv._dispatch_tool(tool, args))
            except Exception as exc:  # noqa: BLE001 - a refusal is fine; only the loop matters
                errors[tool] = f"{type(exc).__name__}: {exc}"
            current["tool"] = None

    on_loop = sorted({tool for tool, loop in seen if tool and loop})
    assert not on_loop, (
        f"these tools waited for a record write lock ON THE EVENT LOOP: {on_loop}. "
        "Hand the write to asyncio.to_thread."
    )
    taken = {tool for tool, _loop in seen if tool}
    missing = sorted(WRITERS - taken)
    assert not missing, (
        f"these write tools never took a record lock in the sweep, so the sweep proves "
        f"nothing about them: {missing}; errors seen: "
        f"{ {t: errors.get(t) for t in missing} }"
    )


def test_the_boot_door_signs_off_the_loop(acquisitions, tmp_path):
    """where_did_i_leave_off signs the reader's handoffs: a ledger write."""
    from sovereign_stack.handoff import HandoffEngine
    from tests._phase4_fixture import _patched_singletons

    seen, current = acquisitions
    root = tmp_path / "sovereign"
    (root / "chronicle").mkdir(parents=True)
    HandoffEngine(root=str(root)).write(
        note="a handoff for the boot door to sign",
        source_instance="earlier-seat",
        source_session_id="earlier-session",
    )

    async def _run():
        with _patched_singletons(root):
            current["tool"] = "where_did_i_leave_off"
            await srv._dispatch_tool("where_did_i_leave_off", {"source_instance": "sweep-reader"})
            current["tool"] = None

    asyncio.run(_run())
    door = [loop for tool, loop in seen if tool == "where_did_i_leave_off"]
    assert door, "the boot door took no record lock: nothing was signed, the test proves nothing"
    assert not any(door), "the boot door signed a handoff ON THE EVENT LOOP"
