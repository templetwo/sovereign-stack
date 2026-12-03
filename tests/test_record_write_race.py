"""Several PROCESSES writing one record file at once: what survives.

A threaded test proves nothing here. The in-process chronicle lock already
serializes threads; the hazard is a second operating-system process (the
service, the bridge, a daemon, a script) writing the same file. Every test in
this file starts real processes with the "spawn" start method and counts the
entries left on disk afterwards. Everything is made up and lives in tmp_path.

The interleaving is FORCED, never raced. The rewriting process is paused inside
its whole-file rewrite, after it has read the file and before it swaps the new
copy in, and the appending process is released into that window. The rewriter
then waits for the appender to report done, for at most PAUSE_SECONDS:

* without a lock shared across processes the append lands in the old copy at
  once and the rewrite then replaces that copy, so the append is gone;
* with one, the appender cannot write until the rewrite is over, the rewriter
  stops waiting after PAUSE_SECONDS, and the append lands in the new copy.

The two rewriters are the real code: resolve_thread_by_id rewriting an
open-threads shard, and metabolism's test-artifact archive rewriting an
insights shard. The appenders are the real record_open_thread and
record_insight.

To measure, run the file alone:
    python -m pytest -q -p no:cacheprovider tests/test_record_write_race.py -s
and read the MEASURED lines.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

from sovereign_stack import memory as memory_module

SRC = str(Path(memory_module.__file__).resolve().parents[1])  # .../src

# Who: the write-lock build of 2026-12-02. Why: the most the paused rewriter waits for
# the appender before it goes on. Measured from: an unlocked append into the
# window finished in well under 0.2 s on the build machine, so 3 s cannot cut a
# real append short. When reached: the rewriter stops waiting and finishes its
# rewrite; under a shared lock that is the expected path, not an error.
PAUSE_SECONDS = 3.0

# Who: as above. Why: a bound on how long a test waits for a child before it
# calls the run broken. Measured from: one round takes about PAUSE_SECONDS plus
# two interpreter starts (under 2 s here). When reached: the test fails and
# names the child that did not finish.
JOIN_SECONDS = 60.0

SESSION = "race-shared-session"


def test_src_is_the_package_dir_the_children_import():
    """SRC goes to every child. If it named the repository root instead of src/,
    the children would import whatever the editable install points at."""
    assert (Path(SRC) / "sovereign_stack" / "memory.py").exists(), SRC
    assert Path(SRC) == Path(memory_module.__file__).resolve().parents[1]


# ── children (module level, so "spawn" can import them) ─────────────────────


def _pause_first_replace(module, in_window, done) -> None:
    real = module.replace_file_atomically
    state = {"paused": False}

    def paused(*args, **kwargs):
        if not state["paused"]:
            state["paused"] = True
            in_window.set()
            done.wait(PAUSE_SECONDS)
        return real(*args, **kwargs)

    module.replace_file_atomically = paused


def _child_resolve_thread_paused(root: str, thread_id: str, in_window, done) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack import memory as m

    _pause_first_replace(m, in_window, done)
    mem = m.ExperientialMemory(root=root)
    mem.resolve_thread_by_id(thread_id, "resolved during the race", session_id=SESSION)


def _child_record_open_thread(root: str, question: str, in_window, done) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack.memory import ExperientialMemory

    in_window.wait(JOIN_SECONDS)
    ExperientialMemory(root=root).record_open_thread(question, domain="race", session_id=SESSION)
    done.set()


def _child_archive_paused(root: str, in_window, done) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack import metabolism as mb

    _pause_first_replace(mb, in_window, done)
    mb._archive_test_artifacts_impl(Path(root))


def _child_record_insight(root: str, content: str, in_window, done) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack.memory import ExperientialMemory

    in_window.wait(JOIN_SECONDS)
    ExperientialMemory(root=root).record_insight(
        domain="race", content=content, session_id=SESSION, layer="hypothesis"
    )
    done.set()


def _child_append_many(root: str, writer: int, count: int, start) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack.memory import ExperientialMemory

    mem = ExperientialMemory(root=root)
    start.wait(JOIN_SECONDS)
    for i in range(count):
        mem.record_insight(
            domain="race",
            content=f"writer {writer} entry {i}",
            session_id=SESSION,
            layer="hypothesis",
        )


def _child_resolve_all(root: str, thread_ids: list, start) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack.memory import ExperientialMemory

    mem = ExperientialMemory(root=root)
    start.wait(JOIN_SECONDS)
    for tid in thread_ids:
        mem.resolve_thread_by_id(tid, f"resolved {tid}", session_id=SESSION)


def _child_open_many(root: str, writer: int, count: int, start) -> None:
    sys.path.insert(0, SRC)
    from sovereign_stack.memory import ExperientialMemory

    mem = ExperientialMemory(root=root)
    start.wait(JOIN_SECONDS)
    for i in range(count):
        mem.record_open_thread(f"writer {writer} question {i}", domain="race", session_id=SESSION)


# ── the rounds ───────────────────────────────────────────────────────────────


def _run_pair(rewriter, rewriter_args, appender, appender_args) -> None:
    ctx = mp.get_context("spawn")
    in_window, done = ctx.Event(), ctx.Event()
    r = ctx.Process(target=rewriter, args=(*rewriter_args, in_window, done))
    a = ctx.Process(target=appender, args=(*appender_args, in_window, done))
    r.start()
    a.start()
    for proc, name in ((a, "appender"), (r, "rewriter")):
        proc.join(JOIN_SECONDS)
        assert not proc.is_alive(), f"the {name} child did not finish in {JOIN_SECONDS}s"
        assert proc.exitcode == 0, f"the {name} child failed (exit code {proc.exitcode})"


def _shard_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def thread_round(tmp_path: Path) -> tuple[bool, bool]:
    """One forced round on an open-threads shard. Returns (append survived,
    resolution survived)."""
    root = tmp_path / "chronicle"
    mem = memory_module.ExperientialMemory(root=str(root))
    mem.record_open_thread("seed question that the rewriter resolves", domain="race")
    shard = root / "open_threads" / "race.jsonl"
    thread_id = _shard_lines(shard)[0]["thread_id"]
    question = "a question asked while the shard was being rewritten"

    _run_pair(
        _child_resolve_thread_paused,
        (str(root), thread_id),
        _child_record_open_thread,
        (str(root), question),
    )
    rows = _shard_lines(shard)
    appended = any(r.get("question") == question for r in rows)
    resolved = any(r.get("thread_id") == thread_id and r.get("resolved") for r in rows)
    return appended, resolved


def insight_round(tmp_path: Path) -> tuple[bool, bool]:
    """One forced round on an insights shard. Returns (append survived, the
    archive's own rewrite survived)."""
    root = tmp_path / "chronicle"
    mem = memory_module.ExperientialMemory(root=str(root))
    mem.record_insight(domain="race", content="x" * 1200, session_id=SESSION, layer="hypothesis")
    mem.record_insight(
        domain="race", content="a real entry that stays", session_id=SESSION, layer="hypothesis"
    )
    shard = root / "insights" / "race" / f"{SESSION}.jsonl"
    content = "an entry written while the shard was being rewritten"

    _run_pair(_child_archive_paused, (str(root),), _child_record_insight, (str(root), content))
    rows = _shard_lines(shard)
    appended = any(r.get("content") == content for r in rows)
    archived = not any(r.get("content") == "x" * 1200 for r in rows)
    return appended, archived


def append_only_round(tmp_path: Path, writers: int = 4, each: int = 30) -> int:
    """Several processes only appending to one shard at once. Returns how many
    entries are missing afterwards."""
    root = tmp_path / "chronicle"
    (root / "insights").mkdir(parents=True)
    ctx = mp.get_context("spawn")
    start = ctx.Event()
    procs = [
        ctx.Process(target=_child_append_many, args=(str(root), w, each, start))
        for w in range(writers)
    ]
    for p in procs:
        p.start()
    time.sleep(1.0)  # let every child import before the gun
    start.set()
    for p in procs:
        p.join(JOIN_SECONDS)
        assert p.exitcode == 0, f"an appending child failed (exit code {p.exitcode})"
    rows = _shard_lines(root / "insights" / "race" / f"{SESSION}.jsonl")
    return writers * each - len(rows)


def unforced_thread_round(
    tmp_path: Path, seeded: int = 40, writers: int = 2, each: int = 30
) -> tuple[int, int]:
    """No pause anywhere: one process resolves `seeded` threads one by one (one
    whole-shard rewrite each) while `writers` processes record `each` new open
    threads in the same shard. Returns (appended threads missing, resolutions
    missing). On unlocked code the count varies from run to run."""
    root = tmp_path / "chronicle"
    mem = memory_module.ExperientialMemory(root=str(root))
    for i in range(seeded):
        mem.record_open_thread(f"seeded question {i}", domain="race")
    shard = root / "open_threads" / "race.jsonl"
    ids = [r["thread_id"] for r in _shard_lines(shard)]
    ctx = mp.get_context("spawn")
    start = ctx.Event()
    procs = [ctx.Process(target=_child_resolve_all, args=(str(root), ids, start))]
    procs += [
        ctx.Process(target=_child_open_many, args=(str(root), w, each, start))
        for w in range(writers)
    ]
    for p in procs:
        p.start()
    time.sleep(1.0)
    start.set()
    for p in procs:
        p.join(JOIN_SECONDS)
        assert p.exitcode == 0, f"a child failed (exit code {p.exitcode})"
    rows = _shard_lines(shard)
    appended = sum(1 for r in rows if str(r.get("question", "")).startswith("writer "))
    resolved = sum(1 for r in rows if r.get("thread_id") in set(ids) and r.get("resolved"))
    return writers * each - appended, seeded - resolved


# ── the tests ────────────────────────────────────────────────────────────────


class TestForcedRewriteRace:
    def test_an_open_thread_appended_during_a_resolve_rewrite_survives(self, tmp_path):
        appended, resolved = thread_round(tmp_path)
        print(f"\nMEASURED threads: append survived={appended} resolution survived={resolved}")
        assert resolved, "the resolve rewrite itself was lost"
        assert appended, (
            "LOST: an open thread recorded by another process while resolve_thread_by_id "
            "was rewriting the shard is gone from the shard"
        )

    def test_an_insight_appended_during_an_archive_rewrite_survives(self, tmp_path):
        appended, archived = insight_round(tmp_path)
        print(f"\nMEASURED insights: append survived={appended} archive survived={archived}")
        assert archived, "the archive rewrite itself was lost"
        assert appended, (
            "LOST: an insight recorded by another process while metabolism was "
            "rewriting the shard is gone from the shard"
        )


class TestUnforcedRace:
    def test_three_processes_on_one_threads_shard_lose_nothing(self, tmp_path):
        """The plain measurement: three processes, one shard, no pause. 60 new
        threads appended while 40 are resolved one rewrite at a time."""
        lost_appends, lost_resolutions = unforced_thread_round(tmp_path)
        print(
            f"\nMEASURED unforced threads: appended missing={lost_appends} of 60, "
            f"resolutions missing={lost_resolutions} of 40"
        )
        assert (lost_appends, lost_resolutions) == (0, 0), (
            f"LOST across processes: {lost_appends} of 60 appended threads and "
            f"{lost_resolutions} of 40 resolutions"
        )


class TestAppendOnly:
    def test_concurrent_appenders_alone_lose_nothing(self, tmp_path):
        """Measured on the base code too: appends opened with O_APPEND, each one
        write of one line, do not lose each other. Kept so a change that breaks
        that is seen."""
        missing = append_only_round(tmp_path)
        print(f"\nMEASURED append-only: 4 processes x 30 entries, missing={missing}")
        assert missing == 0, f"{missing} of 120 appended entries are missing"
