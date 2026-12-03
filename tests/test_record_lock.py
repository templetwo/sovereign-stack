"""The write lock shared by every process that writes a record file.

Where each lock file lives, that a second process waits and then says so by
name, that a killed holder does not block the next writer beyond the wait, that
a reader is never blocked, that the one nesting order is enforced, and that a
forked child never re-enters its parent's hold. Everything runs on made-up
files in tmp_path; every second process is a real one ("spawn" or "fork").
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from sovereign_stack import record_lock
from sovereign_stack.live_store_guard import LiveStoreWriteRefused, live_root
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.record_lock import (
    RecordLockOrderError,
    RecordLockTimeout,
    lock_path_for,
    record_file_lock,
)

SRC = str(Path(record_lock.__file__).resolve().parents[1])

# Who: the write-lock build of 2026-12-02. Why: a short wait so a test that must see
# the lock time out does not spend the production 10 s. Measured from: holds in
# these tests are a few milliseconds. When reached: RecordLockTimeout, which is
# what the tests that use it assert.
SHORT_WAIT = 0.5


@pytest.fixture
def short_wait(monkeypatch):
    monkeypatch.setattr(record_lock, "WAIT_SECONDS", SHORT_WAIT)
    return SHORT_WAIT


# ── where the lock lives ─────────────────────────────────────────────────────


class TestLockPath:
    def test_an_insights_shard_locks_at_the_chronicle_root_never_in_its_domain(self, tmp_path):
        shard = tmp_path / "chronicle" / "insights" / "some-domain" / "s1.jsonl"
        lock = lock_path_for(shard)
        assert lock.parent == (tmp_path / "chronicle" / ".locks").resolve()
        assert lock.name.startswith("s1.jsonl.") and lock.name.endswith(".lock")

    def test_a_nested_open_threads_shard_locks_at_the_chronicle_root(self, tmp_path):
        shard = tmp_path / "chronicle" / "open_threads" / "sub" / "d.jsonl"
        assert lock_path_for(shard).parent == (tmp_path / "chronicle" / ".locks").resolve()

    def test_a_ledger_locks_beside_itself(self, tmp_path):
        ledger = tmp_path / "chronicle" / "supersessions.jsonl"
        assert lock_path_for(ledger).parent == (tmp_path / "chronicle" / ".locks").resolve()
        sig = tmp_path / "handoffs" / "signatures.jsonl"
        assert lock_path_for(sig).parent == (tmp_path / "handoffs" / ".locks").resolve()

    def test_same_name_in_two_domains_gets_two_locks(self, tmp_path):
        a = tmp_path / "chronicle" / "insights" / "a" / "s.jsonl"
        b = tmp_path / "chronicle" / "insights" / "b" / "s.jsonl"
        assert lock_path_for(a) != lock_path_for(b)

    def test_two_spellings_of_one_file_meet_on_one_lock(self, tmp_path):
        real = tmp_path / "real"
        (real / "chronicle" / "insights" / "d").mkdir(parents=True)
        link = tmp_path / "link"
        link.symlink_to(real)
        assert lock_path_for(real / "chronicle/insights/d/s.jsonl") == lock_path_for(
            link / "chronicle/insights/d/s.jsonl"
        )

    def test_computing_the_path_creates_nothing(self, tmp_path):
        lock_path_for(tmp_path / "chronicle" / "insights" / "d" / "s.jsonl")
        assert list(tmp_path.iterdir()) == []

    def test_a_live_record_file_is_refused_before_any_lock_file_is_made(self):
        target = live_root() / "chronicle" / "insights" / "made-up" / "x.jsonl"
        with pytest.raises(LiveStoreWriteRefused), record_file_lock(target):
            pass
        assert not lock_path_for(target).exists()

    def test_a_domain_emptied_by_metabolism_can_still_be_removed(self, tmp_path):
        mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
        mem.record_insight(domain="gone", content="x" * 1200, session_id="s")
        from sovereign_stack import metabolism

        result = metabolism._archive_test_artifacts_impl(tmp_path / "chronicle")
        assert result["domains_removed"] == 1
        assert not (tmp_path / "chronicle" / "insights" / "gone").exists()


# ── in one process ───────────────────────────────────────────────────────────


class TestInProcess:
    def test_reentrant_in_one_thread(self, tmp_path):
        f = tmp_path / "x.jsonl"
        with record_file_lock(f), record_file_lock(f):
            pass
        with record_file_lock(f):  # released fully: takes again at once
            pass

    def test_a_second_thread_waits_then_says_which_file(self, tmp_path, short_wait):
        f = tmp_path / "x.jsonl"
        caught: list[BaseException] = []

        def other():
            try:
                with record_file_lock(f):
                    pass
            except BaseException as exc:  # noqa: BLE001
                caught.append(exc)

        with record_file_lock(f):
            t = threading.Thread(target=other)
            t.start()
            t.join(5)
        assert caught and isinstance(caught[0], RecordLockTimeout)
        message = str(caught[0])
        assert str(f) in message and "Nothing was written" in message
        assert f"{SHORT_WAIT:g}s" in message

    def test_the_lock_is_released_when_the_block_raises(self, tmp_path, short_wait):
        f = tmp_path / "x.jsonl"
        with pytest.raises(ValueError), record_file_lock(f):
            raise ValueError("inside")
        done = []
        t = threading.Thread(target=lambda: done.append(record_file_lock(f).__enter__()))
        t.start()
        t.join(5)
        assert done, "the lock was still held after the block raised"


class TestOrder:
    def test_a_ledger_inside_a_record_lock_is_allowed(self, tmp_path):
        with (
            record_file_lock(tmp_path / "a.jsonl"),
            record_file_lock(tmp_path / "ledger.jsonl", leaf=True),
        ):
            pass

    def test_two_record_locks_nest_only_in_ascending_order(self, tmp_path):
        """The one order: record locks by ascending lock-file path."""
        a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
        low, high = sorted([a, b], key=lambda p: str(lock_path_for(p)))
        with record_file_lock(low), record_file_lock(high):
            pass
        outer = record_file_lock(high)
        inner = record_file_lock(low)
        with outer, pytest.raises(RecordLockOrderError), inner:
            pass

    def test_record_file_locks_takes_several_in_the_one_order(self, tmp_path, monkeypatch):
        taken = []
        real = record_lock._acquire
        monkeypatch.setattr(
            record_lock, "_acquire", lambda lp, rp: taken.append(str(lp)) or real(lp, rp)
        )
        files = [tmp_path / n for n in ("z.jsonl", "a.jsonl", "m.jsonl", "a.jsonl")]
        with record_lock.record_file_locks(*files):
            pass
        assert taken == sorted({str(lock_path_for(f)) for f in files})

    def test_a_refused_second_lock_releases_the_first(self, tmp_path, short_wait):
        """record_file_locks is all or nothing: when one lock cannot be got,
        the ones already taken are let go."""
        a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
        low, high = sorted([a, b], key=lambda p: str(lock_path_for(p)))
        proc, release = _spawn(_child_hold, str(high))
        try:
            with pytest.raises(RecordLockTimeout), record_lock.record_file_locks(a, b):
                pass
            done = []
            t = threading.Thread(target=lambda: done.append(record_file_lock(low).__enter__()))
            t.start()
            t.join(5)
            assert done, "the first lock was still held after the second was refused"
        finally:
            release.set()
            proc.join(30)

    def test_nothing_may_be_taken_inside_a_ledger_lock(self, tmp_path):
        outer = record_file_lock(tmp_path / "ledger.jsonl", leaf=True)
        inner = record_file_lock(tmp_path / "other.jsonl", leaf=True)
        with outer, pytest.raises(RecordLockOrderError), inner:
            pass

    def test_record_insight_with_supersedes_nests_only_in_the_allowed_order(self, tmp_path):
        """The one real nesting: an insights shard, then the "replaced by" ledger."""
        mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
        mem.record_insight(domain="d", content="first", session_id="s")
        from sovereign_stack.provenance import derive_claim_id

        row = json.loads((tmp_path / "chronicle/insights/d/s.jsonl").read_text().splitlines()[0])
        mem.record_insight(
            domain="d",
            content="second",
            session_id="s",
            supersedes=[derive_claim_id(row)],
            carry_forward_summary="the first still dates the start",
        )
        assert (tmp_path / "chronicle" / "supersessions.jsonl").exists()


# ── across processes ─────────────────────────────────────────────────────────


def _child_hold(record: str, held, release, src: str) -> None:
    sys.path.insert(0, src)
    from sovereign_stack.record_lock import record_file_lock as lock

    with lock(record):
        held.set()
        release.wait(60)


def _child_hold_forever(record: str, held, src: str) -> None:
    sys.path.insert(0, src)
    from sovereign_stack.record_lock import record_file_lock as lock

    with lock(record):
        held.set()
        while True:
            time.sleep(1)


def _spawn(target, *args):
    ctx = mp.get_context("spawn")
    held = ctx.Event()
    extra = ctx.Event()
    proc = ctx.Process(
        target=target,
        args=(*args, held, extra, SRC) if target is _child_hold else (*args, held, SRC),
    )
    proc.start()
    assert held.wait(30), "the child never took the lock"
    return proc, extra


class TestAcrossProcesses:
    def test_a_second_process_holding_it_makes_this_one_wait_then_refuse(
        self, tmp_path, short_wait
    ):
        f = tmp_path / "chronicle" / "insights" / "d" / "s.jsonl"
        proc, release = _spawn(_child_hold, str(f))
        try:
            started = time.monotonic()
            with pytest.raises(RecordLockTimeout) as info, record_file_lock(f):
                pass
            waited = time.monotonic() - started
            assert SHORT_WAIT <= waited < SHORT_WAIT + 1.0
            assert str(f) in str(info.value)
        finally:
            release.set()
            proc.join(30)
        with record_file_lock(f):  # the holder let go: taken at once
            pass

    def test_a_killed_holder_does_not_block_the_next_writer(self, tmp_path):
        """SIGKILL while holding: the kernel drops the lock with the process."""
        f = tmp_path / "chronicle" / "open_threads" / "d.jsonl"
        proc, _ = _spawn(_child_hold_forever, str(f))
        os.kill(proc.pid, signal.SIGKILL)
        proc.join(30)
        started = time.monotonic()
        with record_file_lock(f):
            pass
        waited = time.monotonic() - started
        print(f"\nMEASURED next writer after a killed holder: {waited:.4f}s")
        assert waited < record_lock.WAIT_SECONDS
        assert waited < 1.0

    def test_a_reader_is_never_blocked_while_another_process_holds_the_locks(
        self, tmp_path, short_wait
    ):
        root = tmp_path / "chronicle"
        mem = ExperientialMemory(root=str(root))
        mem.record_insight(domain="d", content="readable entry", session_id="s")
        mem.record_open_thread("a readable thread", domain="d")
        from sovereign_stack import provenance

        shard = root / "insights" / "d" / "s.jsonl"
        threads = root / "open_threads" / "d.jsonl"
        ledger = root / "supersessions.jsonl"
        ledger.write_text("")
        procs = [_spawn(_child_hold, str(p)) for p in (shard, threads, ledger)]
        try:
            started = time.monotonic()
            found = mem.recall_insights(domain="d", limit=5)
            open_threads = mem.get_open_threads(domain="d")
            provenance.load_supersessions(ledger)
            took = time.monotonic() - started
        finally:
            for proc, release in procs:
                release.set()
                proc.join(30)
        assert any("readable entry" in str(e.get("content")) for e in found)
        assert any("readable thread" in str(t.get("question")) for t in open_threads)
        assert took < SHORT_WAIT, f"a read took {took:.2f}s while the locks were held"


def _forked_child_tries(record: str, out) -> None:
    try:
        with record_file_lock(record):
            out.put("took it")
    except RecordLockTimeout:
        out.put("waited and refused")


@pytest.mark.skipif(sys.platform == "win32", reason="fork")
def test_a_forked_child_never_reenters_its_parents_hold(tmp_path, short_wait):
    """The child inherits the parent's thread-local record of held locks and a
    copy of its descriptor. It must treat the lock as NOT held and wait."""
    f = tmp_path / "x.jsonl"
    ctx = mp.get_context("fork")
    out = ctx.Queue()
    with record_file_lock(f):
        child = ctx.Process(target=_forked_child_tries, args=(str(f), out))
        child.start()
        child.join(30)
    assert out.get(timeout=5) == "waited and refused"
