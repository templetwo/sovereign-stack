"""A call that writes two record files writes both or neither (review LK5).

resolve_thread_by_id writes the thread's shard and an insights shard;
close_session writes the reflection's and the surprise's insights shards (and a
handoff file, which takes no lock). Each takes every lock it needs BEFORE its
first write, so when another PROCESS holds the SECOND lock past the wait, the
call is refused with the record files byte for byte as they were, the answer
names the file, and a retry after the holder lets go writes each part once.

Also here: record_insight's parent re-make names its file and its tries when
they run out (review Z4), and the full boot door still serves a named seat its
whole door when the signatures ledger has been cut short (review note 3).
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path

import pytest

from sovereign_stack import memory as memory_module
from sovereign_stack import record_lock
from sovereign_stack import server as srv
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.record_lock import RecordLockTimeout, lock_path_for
from tests import test_contract_walker as walker

SRC = str(Path(record_lock.__file__).resolve().parents[1])

# Who: the write-lock fix of 2026-12-02. Why: the refusal must come from the
# wait running out, without spending the production 10 s per test. Measured
# from: the holds here are a child sleeping on an event. When reached:
# RecordLockTimeout, which is what these tests assert.
SHORT_WAIT = 0.5


@pytest.fixture
def short_wait(monkeypatch):
    monkeypatch.setattr(record_lock, "WAIT_SECONDS", SHORT_WAIT)


def _child_hold(record: str, held, release, src: str) -> None:
    sys.path.insert(0, src)
    from sovereign_stack.record_lock import record_file_lock

    with record_file_lock(record):
        held.set()
        release.wait(60)


def _hold_in_another_process(record: Path):
    ctx = mp.get_context("spawn")
    held, release = ctx.Event(), ctx.Event()
    proc = ctx.Process(target=_child_hold, args=(str(record), held, release, SRC))
    proc.start()
    assert held.wait(30), "the holding process never took the lock"
    return proc, release


def _snapshot(root: Path) -> dict[str, bytes]:
    """Every record file under root, by path, skipping the lock files and the
    dispatcher's own spiral state."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and ".locks" not in path.parts and path.name != "spiral_state.json":
            out[str(path.relative_to(root))] = path.read_bytes()
    return out


@pytest.fixture
def order(monkeypatch):
    """Events in order: ("lock", lock path) and ("write", file)."""
    events: list[tuple[str, str]] = []
    real_acquire = record_lock._acquire
    real_replace = memory_module.replace_file_atomically

    def acquire(lock_path, record_path):
        events.append(("lock", str(lock_path)))
        return real_acquire(lock_path, record_path)

    def replace(path, *a, **k):
        events.append(("write", str(path)))
        return real_replace(path, *a, **k)

    monkeypatch.setattr(record_lock, "_acquire", acquire)
    monkeypatch.setattr(memory_module, "replace_file_atomically", replace)
    return events


# ── resolve_thread_by_id ─────────────────────────────────────────────────────


def _open_thread(tmp_path: Path):
    mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
    mem.record_open_thread("a made-up question to resolve", domain="race")
    shard = tmp_path / "chronicle" / "open_threads" / "race.jsonl"
    thread_id = json.loads(shard.read_text().splitlines()[0])["thread_id"]
    return mem, thread_id, mem._insight_shard_path("race", "fix-session")


class TestResolveThreadById:
    def test_the_second_lock_held_elsewhere_leaves_everything_as_it_was(self, tmp_path, short_wait):
        mem, thread_id, insight_shard = _open_thread(tmp_path)
        before = _snapshot(tmp_path)
        proc, release = _hold_in_another_process(insight_shard)
        try:
            with pytest.raises(RecordLockTimeout) as info:
                mem.resolve_thread_by_id(thread_id, "the made-up answer", session_id="fix-session")
            assert str(insight_shard) in str(info.value)
            assert _snapshot(tmp_path) == before, "a refused resolve changed a record file"
        finally:
            release.set()
            proc.join(30)

        path = mem.resolve_thread_by_id(thread_id, "the made-up answer", session_id="fix-session")
        assert path, "the retry did not find the thread still open"
        rows = [json.loads(x) for x in insight_shard.read_text().splitlines()]
        assert [r["resolved_thread_id"] for r in rows] == [thread_id]
        threads = (tmp_path / "chronicle/open_threads/race.jsonl").read_text()
        assert json.loads(threads.splitlines()[0])["resolved"] is True

    def test_both_locks_are_taken_before_the_first_write_in_the_one_order(self, tmp_path, order):
        mem, thread_id, insight_shard = _open_thread(tmp_path)
        thread_shard = tmp_path / "chronicle" / "open_threads" / "race.jsonl"
        order.clear()
        mem.resolve_thread_by_id(thread_id, "answer", session_id="fix-session")
        first_write = next(i for i, e in enumerate(order) if e[0] == "write")
        locks_before = [e[1] for e in order[:first_write] if e[0] == "lock"]
        expected = sorted([str(lock_path_for(thread_shard)), str(lock_path_for(insight_shard))])
        assert locks_before == expected

    def test_the_shard_path_helper_is_the_path_record_insight_writes(self, tmp_path):
        mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
        written = mem.record_insight(domain=" Some, Domain ", content="x", session_id="s1")
        assert str(mem._insight_shard_path(" Some, Domain ", "s1")) == str(written)


# ── close_session ────────────────────────────────────────────────────────────


CLOSE_ARGS = {
    "what_i_learned": "a made-up lesson",
    "what_surprised_me": "a made-up surprise",
    "what_to_pick_up": "a made-up next step",
    "source_instance": "made-up-seat",
}


class TestCloseSession:
    def test_the_second_lock_held_elsewhere_leaves_everything_as_it_was(self, short_wait):
        with walker._hermetic_env() as tmp_root:
            mem = srv.experiential
            sid = srv.spiral_state.session_id
            shards = sorted(
                [
                    mem._insight_shard_path("reflection", sid),
                    mem._insight_shard_path("surprise", sid),
                ],
                key=lambda p: str(lock_path_for(p)),
            )
            second = shards[1]
            before = _snapshot(tmp_root)
            proc, release = _hold_in_another_process(second)
            try:
                with pytest.raises(RecordLockTimeout) as info:
                    asyncio.run(srv._dispatch_tool("close_session", dict(CLOSE_ARGS)))
                assert str(second) in str(info.value)
                assert _snapshot(tmp_root) == before, "a refused close changed a record file"
            finally:
                release.set()
                proc.join(30)

            asyncio.run(srv._dispatch_tool("close_session", dict(CLOSE_ARGS)))
            for domain, content in (
                ("reflection", "a made-up lesson"),
                ("surprise", "a made-up surprise"),
            ):
                rows = mem._insight_shard_path(domain, sid).read_text().splitlines()
                assert [json.loads(r)["content"] for r in rows].count(content) == 1
            notes = [
                json.loads(p.read_text()).get("note")
                for p in (tmp_root / "handoffs").glob("*.json")
            ]
            assert notes.count("a made-up next step") == 1

    def test_both_shard_locks_are_taken_before_the_first_write(self, monkeypatch):
        events: list[tuple[str, str]] = []
        real_acquire = record_lock._acquire
        monkeypatch.setattr(
            record_lock,
            "_acquire",
            lambda lp, rp: events.append(("lock", str(lp))) or real_acquire(lp, rp),
        )
        real_open = open

        def watched_open(file, mode="r", *a, **k):
            if "a" in mode and str(file).endswith(".jsonl"):
                events.append(("write", str(file)))
            return real_open(file, mode, *a, **k)

        with walker._hermetic_env():
            mem = srv.experiential
            sid = srv.spiral_state.session_id
            expected = sorted(
                str(lock_path_for(mem._insight_shard_path(d, sid)))
                for d in ("reflection", "surprise")
            )
            events.clear()  # the environment's own seeding is not this call
            monkeypatch.setattr("builtins.open", watched_open)
            asyncio.run(srv._dispatch_tool("close_session", dict(CLOSE_ARGS)))
            monkeypatch.undo()
        first_write = next(i for i, e in enumerate(events) if e[0] == "write")
        assert [e[1] for e in events[:first_write] if e[0] == "lock"] == expected


# ── record_insight's tries (Z4) ──────────────────────────────────────────────


def test_spent_parent_tries_name_the_file_and_the_count(tmp_path, monkeypatch):
    mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
    target = mem._insight_shard_path("gone", "s1")
    real_open = open

    def vanishing(file, mode="r", *a, **k):
        if str(file) == str(target) and "a" in mode:
            raise FileNotFoundError(2, "No such file or directory", str(file))
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr("builtins.open", vanishing)
    with pytest.raises(FileNotFoundError) as info:
        mem.record_insight(domain="gone", content="never lands", session_id="s1")
    monkeypatch.undo()
    message = str(info.value)
    assert str(target) in message
    assert f"{memory_module._PARENT_TRIES} times" in message
    assert not target.exists()


# ── the boot door with a cut signatures ledger (note 3) ──────────────────────


def test_the_boot_door_still_serves_a_seat_when_signing_is_refused(tmp_path):
    from sovereign_stack.handoff import HandoffEngine
    from tests._phase4_fixture import _patched_singletons

    root = tmp_path / "sovereign"
    (root / "chronicle").mkdir(parents=True)
    engine = HandoffEngine(root=str(root))
    engine.write(
        note="an older made-up handoff", source_instance="earlier-seat", source_session_id="s"
    )

    async def door(reader: str) -> str:
        with _patched_singletons(root):
            result = await srv._dispatch_tool("where_did_i_leave_off", {"source_instance": reader})
        return result[0].text

    asyncio.run(door("first-reader"))  # signs: this process now knows the ledger's size
    ledger = root / "handoffs" / "signatures.jsonl"
    assert ledger.read_text().strip(), "the first boot signed nothing"
    engine.write(
        note="a newer made-up handoff", source_instance="earlier-seat", source_session_id="s"
    )
    os.truncate(ledger, 0)  # the cut, under this running process

    text = asyncio.run(door("second-reader"))
    assert "WHERE DID I LEAVE OFF" in text
    assert "a newer made-up handoff" in text
    assert "SIGNING REFUSED" in text and str(ledger) in text
    assert "NOT signed" in text
    assert ledger.read_bytes() == b"", "something was signed after the refusal"
