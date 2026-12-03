"""Crash-safe rewrites: every whole-file rewrite of the record goes through
``sovereign_stack.atomic_io.replace_file_atomically``.

The defect: a rewrite did ``open(path, "w")`` (or ``Path.write_text``) on the
live file. That call empties the file before writing, so a process that dies
mid-write leaves the file empty or half written. These tests prove, offline and
on temporary roots with made-up content:

1. THE HELPER. A replace leaves exactly the new bytes, the old file's mode and
   no temporary file. A failure in the middle of the write, or at the swap,
   leaves the ORIGINAL file byte for byte, removes the temporary file, and
   raises. A leftover temporary file (a crash between write and swap) is never
   picked up by the record's real readers.
2. EVERY CHANGED SITE. With a failure injected mid-write the stored file is
   unchanged and the call fails loudly; without one, the stored file is byte for
   byte what the old ``open(path, "w")`` write of the same content produces.
3. THE THREAD RESOLVE PATHS against the base commit itself: the bytes written
   by ``resolve_thread`` and ``resolve_thread_by_id`` equal the bytes the base
   commit's code writes from the same input at the same frozen instant.

HOW THE MID-WRITE FAILURE IS INJECTED. ``builtins.open`` is wrapped: a
truncating write opened on a path under the test's tmp dir, or on a raw file
descriptor (how the helper opens its temporary file), writes HALF of what it is
given and then raises ENOSPC. The same injection hits the old code's
``open(path, "w")`` and the new helper alike, which is what makes the
thread-resolve tests red on the base code and green on this one.
"""

from __future__ import annotations

import asyncio
import builtins
import errno
import json
import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from sovereign_stack import consciousness, memory, metabolism, spiral
from sovereign_stack.atomic_io import TEMP_SUFFIX, replace_file_atomically, temp_name_for
from sovereign_stack.memory import ExperientialMemory, iter_thread_shards

BASE_COMMIT = "fc7cf4c"
REPO = Path(__file__).resolve().parents[1]


# ── the injected failures ───────────────────────────────────────────────────


class _HalfWriter:
    """A file whose first write lands half its data and then fails, as a disk
    filling up (or a process dying) mid-write would leave it."""

    def __init__(self, f):
        self._f = f

    def write(self, data):
        self._f.write(data[: max(1, len(data) // 2)])
        self._f.flush()
        raise OSError(errno.ENOSPC, "injected: no space left mid-write")

    def __getattr__(self, name):
        return getattr(self._f, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._f.close()
        return False


def _under(file, root: Path) -> bool:
    try:
        return Path(os.path.realpath(file)).is_relative_to(Path(os.path.realpath(root)))
    except (TypeError, ValueError):
        return False


@pytest.fixture
def fail_mid_write(monkeypatch, tmp_path):
    """Arm the mid-write failure; returns a list that records each failed write."""
    real_open = builtins.open
    hits: list[object] = []

    def faulty_open(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        truncating = ("w" in mode or "x" in mode) and "a" not in mode
        if truncating and (isinstance(file, int) or _under(file, tmp_path)):
            hits.append(file)
            return _HalfWriter(f)
        return f

    monkeypatch.setattr(builtins, "open", faulty_open)
    return hits


def _temps_in(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(TEMP_SUFFIX))


# ── 1. the helper ───────────────────────────────────────────────────────────


def test_a_replace_leaves_the_new_bytes_the_old_mode_and_no_temp(tmp_path):
    target = tmp_path / "shard.jsonl"
    target.write_text('{"a": 1}\n')
    os.chmod(target, 0o640)
    replace_file_atomically(target, '{"a": 2}\n{"b": 3}\n')
    assert target.read_bytes() == b'{"a": 2}\n{"b": 3}\n'
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["shard.jsonl"]


def test_a_new_file_gets_the_mode_open_w_would_have_given_it(tmp_path):
    control = tmp_path / "control.json"
    with open(control, "w") as f:
        f.write("{}")
    replace_file_atomically(tmp_path / "new.json", "{}")
    assert stat.S_IMODE((tmp_path / "new.json").stat().st_mode) == stat.S_IMODE(
        control.stat().st_mode
    )


def test_bytes_and_callable_and_encoding_write_what_open_w_writes(tmp_path):
    text = "made-up line with a non-ascii character: é\n"
    replace_file_atomically(tmp_path / "a.txt", text, encoding="utf-8")
    with open(tmp_path / "a.ref", "w", encoding="utf-8") as f:
        f.write(text)
    assert (tmp_path / "a.txt").read_bytes() == (tmp_path / "a.ref").read_bytes()

    replace_file_atomically(tmp_path / "b.bin", b"\x00\x01raw")
    assert (tmp_path / "b.bin").read_bytes() == b"\x00\x01raw"

    doc = {"z": [1, 2], "a": {"nested": "made-up"}}
    replace_file_atomically(tmp_path / "c.json", lambda f: json.dump(doc, f, indent=2))
    with open(tmp_path / "c.ref", "w") as f:
        json.dump(doc, f, indent=2)
    assert (tmp_path / "c.json").read_bytes() == (tmp_path / "c.ref").read_bytes()


def test_a_failure_mid_write_leaves_the_original_and_no_temp(tmp_path):
    target = tmp_path / "shard.jsonl"
    original = b'{"thread": "made-up", "resolved": false}\n'
    target.write_bytes(original)

    def half_then_fail(f):
        f.write('{"thread": "made-up", ')
        raise OSError(errno.ENOSPC, "injected")

    with pytest.raises(OSError, match="injected"):
        replace_file_atomically(target, half_then_fail)
    assert target.read_bytes() == original
    assert _temps_in(tmp_path) == []


def test_a_failure_mid_write_via_open_leaves_the_original(tmp_path, fail_mid_write):
    target = tmp_path / "shard.jsonl"
    target.write_bytes(b"original\n")
    with pytest.raises(OSError, match="injected"):
        replace_file_atomically(target, "replacement that never fully lands\n")
    assert fail_mid_write, "the injection never fired: this test proved nothing"
    assert target.read_bytes() == b"original\n"
    assert _temps_in(tmp_path) == []


def test_a_failure_at_the_swap_leaves_the_original_and_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_bytes(b'{"old": true}')
    real_replace = os.replace

    def failing_replace(src, dst, *a, **k):
        if Path(dst) == Path(os.path.realpath(target)):
            raise OSError(errno.EIO, "injected at the swap")
        return real_replace(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="injected at the swap"):
        replace_file_atomically(target, '{"new": true}')
    assert target.read_bytes() == b'{"old": true}'
    assert _temps_in(tmp_path) == []


def test_a_keyboard_interrupt_mid_write_also_cleans_up(tmp_path):
    target = tmp_path / "x.json"
    target.write_bytes(b"keep")

    def interrupted(f):
        f.write("part")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        replace_file_atomically(target, interrupted)
    assert target.read_bytes() == b"keep"
    assert _temps_in(tmp_path) == []


def test_a_symlinked_target_is_written_through_and_stays_a_link(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("old")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    replace_file_atomically(link, "new")
    assert link.is_symlink()
    assert real.read_text() == "new"


def test_a_long_name_still_gets_a_temp_name_that_fits(tmp_path):
    # An open-threads shard is named after its domain, which can be long. The
    # temporary name is the original plus 38 characters; it must still fit.
    name = ("d" * 244) + ".jsonl"  # 250 bytes, the length of a long domain
    target = tmp_path / name
    target.write_text("old\n")
    replace_file_atomically(target, "new\n")
    assert target.read_text() == "new\n"
    for _ in range(50):
        candidate = temp_name_for(name, 255)
        assert len(os.fsencode(candidate)) <= 255
        assert candidate.startswith(".") and candidate.endswith(TEMP_SUFFIX)
    multibyte = "é" * 200 + ".jsonl"  # 406 bytes in UTF-8, cut on a boundary
    assert len(os.fsencode(temp_name_for(multibyte, 255))) <= 255


def test_temp_names_are_unique():
    assert len({temp_name_for("x.jsonl") for _ in range(500)}) == 500


# ── leftovers are never read as a record ────────────────────────────────────


def _leftover(directory: Path, beside: str, body: str) -> Path:
    path = directory / temp_name_for(beside)
    path.write_text(body)
    return path


def test_a_leftover_temp_is_not_a_thread_shard(tmp_path):
    mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
    mem.record_open_thread(question="made-up question one", domain="probe")
    shard = mem.threads_dir / "probe.jsonl"
    leftover_line = json.dumps(
        {"question": "LEFTOVER must never surface", "thread_id": "x", "resolved": False}
    )
    _leftover(mem.threads_dir, "probe.jsonl", leftover_line + "\n")
    assert iter_thread_shards(mem.threads_dir) == [shard]
    questions = [t.get("question") for t in mem.get_open_threads()]
    assert questions == ["made-up question one"]


def test_a_leftover_temp_is_not_a_handoff(tmp_path):
    from sovereign_stack.daemons.synthesis_daemon import read_recent_handoffs
    from sovereign_stack.handoff import HandoffEngine

    engine = HandoffEngine(root=str(tmp_path / "handoffs"))
    rec = engine.write(
        note="made-up note", source_session_id="s", source_instance="test-seat", thread="t"
    )
    name = Path(rec["_path"]).name
    _leftover(engine.root, name, json.dumps({"note": "LEFTOVER", "timestamp": "x"}))
    assert [h.get("note") for h in engine.all()] == ["made-up note"]
    notes = [h.get("note") for h in read_recent_handoffs(engine.root, recent_hours=24 * 365)]
    assert "LEFTOVER" not in notes


def test_a_leftover_temp_is_not_a_pending_proposal(tmp_path):
    from bridge_core.context import BridgeContext
    from bridge_core.pending_writes import _load_proposal, list_pending_writes

    ctx = BridgeContext(
        substrate="test-substrate",
        pending_writes_dir=tmp_path / "pending",
        audit_dir=tmp_path / "audit",
        sessions_dir=tmp_path / "sessions",
        ring_1_tools=frozenset(),
        ring_2_tools=frozenset(),
        commit_targets={},
    )
    ctx.pending_writes_dir.mkdir()
    pid = "abcdef12-0000-0000-0000-000000000000"
    name = f"2026-01-01T00-00-00_record_insight_{pid[:8]}.json"
    _leftover(ctx.pending_writes_dir, name, json.dumps({"proposal_id": pid}))
    assert list_pending_writes(ctx) == []
    with pytest.raises(FileNotFoundError):
        _load_proposal(ctx, pid)


# ── 2. every changed site ───────────────────────────────────────────────────


def _tee(monkeypatch, module, shadow_dir: Path) -> list[tuple[Path, Path]]:
    """Route `module`'s replace calls through the real helper AND, beside it,
    the old code's own write (`open(path, "w")` on the file) into a shadow
    file, with the same content argument at the same moment. After the call,
    each real file must equal its shadow byte for byte."""
    real = module.replace_file_atomically
    pairs: list[tuple[Path, Path]] = []
    shadow_dir.mkdir(parents=True, exist_ok=True)

    def tee(path, content, *, encoding=None):
        shadow = shadow_dir / f"{len(pairs)}.old"
        if isinstance(content, bytes):
            Path(shadow).write_bytes(content)
        else:
            with open(shadow, "w", encoding=encoding) as f:
                if callable(content):
                    content(f)
                else:
                    f.write(content)
        real(path, content, encoding=encoding)
        pairs.append((Path(path), shadow))

    monkeypatch.setattr(module, "replace_file_atomically", tee)
    return pairs


def _assert_teed(pairs):
    assert pairs, "the site never wrote: this test proved nothing"
    for real, shadow in pairs:
        assert real.read_bytes() == shadow.read_bytes(), real


def _seed_threads(root: Path) -> tuple[ExperientialMemory, Path, str]:
    mem = ExperientialMemory(root=str(root / "chronicle"))
    mem.record_open_thread(question="made-up question alpha", domain="probe")
    mem.record_open_thread(question="made-up question beta", domain="probe")
    shard = mem.threads_dir / "probe.jsonl"
    tid = json.loads(shard.read_text().splitlines()[1])["thread_id"]
    return mem, shard, tid


@pytest.mark.parametrize("path", ["resolve_thread", "resolve_thread_by_id"])
def test_resolving_a_thread_fails_loudly_and_leaves_the_shard_whole(path, tmp_path, fail_mid_write):
    # RED ON THE BASE CODE: there open(shard, "w") empties the shard first,
    # and the injected failure leaves half a line where the domain was.
    mem, shard, tid = _seed_threads(tmp_path)
    before = shard.read_bytes()
    with pytest.raises(OSError, match="injected"):
        if path == "resolve_thread":
            mem.resolve_thread("probe", "question beta", "made-up answer", session_id="s")
        else:
            mem.resolve_thread_by_id(tid, "made-up answer", session_id="s")
    assert fail_mid_write, "the injection never fired: this test proved nothing"
    assert shard.read_bytes() == before, "the shard was emptied or torn by the failed write"
    assert _temps_in(shard.parent) == []


@pytest.mark.parametrize("path", ["resolve_thread", "resolve_thread_by_id"])
def test_resolving_a_thread_writes_the_bytes_the_old_write_wrote(path, tmp_path, monkeypatch):
    mem, shard, tid = _seed_threads(tmp_path)
    pairs = _tee(monkeypatch, memory, tmp_path / "shadow")
    if path == "resolve_thread":
        assert mem.resolve_thread("probe", "question beta", "made-up answer", session_id="s")
    else:
        assert mem.resolve_thread_by_id(tid, "made-up answer", session_id="s")
    _assert_teed(pairs)
    assert json.loads(shard.read_text().splitlines()[1])["resolved"] is True


# Every other changed site: (name, setup(root) -> (module, target, act)).
# `act()` performs the write; `target` is the file it rewrites.


def _site_remember(root):
    # The file is named to the second, so a second call within the same second
    # with the same summary rewrites it; the target is the whole store.
    eng = memory.MemoryEngine(root=str(root / "memories"))
    eng.remember("made-up memory", outcome="learning", summary="same")
    act = lambda: eng.remember("made-up memory", outcome="learning", summary="same")  # noqa: E731
    return memory, root / "memories", act


def _site_archive_blob(root):
    mem = ExperientialMemory(root=str(root / "chronicle"))
    blobs = mem.archives_dir

    def act():
        mem.archive_exchange(content="made-up verbatim exchange", source="test-source")

    return memory, blobs, act


def _site_spiral(root):
    path = root / "spiral_state.json"
    state = spiral.SpiralState(session_id="made-up-session")
    spiral.save_spiral_state(state, path)
    state.tool_call_count = 7
    return spiral, path, lambda: spiral.save_spiral_state(state, path)


def _site_compaction(root):
    from sovereign_stack import compaction_memory

    buf = compaction_memory.CompactionMemoryBuffer(root / "compaction")
    buf._save()
    return compaction_memory, buf.buffer_file, buf._save


def _site_daemon_state(root):
    from sovereign_stack.daemons import base

    holder = SimpleNamespace(state_path=root / "daemon" / "state.json")
    base.BaseDaemon._save_state(holder, base.DaemonState())
    state = base.DaemonState(halt_reason="made-up reason")
    return base, holder.state_path, lambda: base.BaseDaemon._save_state(holder, state)


def _site_scan_marker(root):
    from sovereign_stack import signal_ledger

    signal_ledger._write_scan_marker({"open": 0}, {"probe": "ok"}, root=root)
    path = signal_ledger.scan_marker_path(root)
    return (
        signal_ledger,
        path,
        lambda: signal_ledger._write_scan_marker({"open": 1}, {"probe": "ok"}, root=root),
    )


def _site_post_fix(root, monkeypatch):
    from sovereign_stack import post_fix_tools

    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    wid = post_fix_tools._new_watch_id()
    watch = {"watch_id": wid, "status": "active", "note": "made-up"}
    post_fix_tools.save_watch(watch)
    path = post_fix_tools._watch_path(wid)
    watch2 = {**watch, "note": "made-up, changed"}
    return post_fix_tools, path, lambda: post_fix_tools.save_watch(watch2)


def _site_connectivity_cleanup(root):
    from sovereign_stack import connectivity_tools

    connectivity_tools.stack_write_check("probe-seat", sovereign_root=root)
    path = (
        root / "chronicle" / "insights" / "connectivity-test,write-path-verify" / "probe-seat.jsonl"
    )

    def act():
        connectivity_tools.stack_write_check("probe-seat", cleanup=True, sovereign_root=root)

    return connectivity_tools, path, act


def _site_reflection_ack(root):
    from sovereign_stack import reflections

    rdir = root / "reflections"
    rdir.mkdir()
    path = rdir / "2026-01-01.jsonl"
    rows = [
        {"id": "r1", "observation": "made-up observation one", "extra_field": "kept"},
        {"id": "r2", "observation": "made-up observation two"},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return (
        reflections,
        path,
        lambda: reflections.ack_reflection("r1", "engage", note="n", by="t", reflections_dir=rdir),
    )


def _site_bridge_proposal(root):
    from bridge_core import pending_writes

    path = root / "pending" / "p.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"status": "pending"}, indent=2))
    proposal = SimpleNamespace(to_dict=lambda: {"status": "approved", "when": "made-up"})
    return pending_writes, path, lambda: pending_writes._save_proposal(proposal, path)


def _site_openai_proposal(root):
    from openai_bridge import pending_writes

    path = root / "pending" / "p.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"status": "pending"}, indent=2))
    proposal = SimpleNamespace(to_dict=lambda: {"status": "rejected", "when": "made-up"})
    return pending_writes, path, lambda: pending_writes._save_proposal(proposal, path)


def _site_handoff_consumed(root):
    from sovereign_stack import handoff

    engine = handoff.HandoffEngine(root=str(root / "handoffs"))
    rec = engine.write(
        note="made-up handoff", source_session_id="s", source_instance="test-seat", thread="t"
    )
    path = Path(rec["_path"])
    return handoff, path, lambda: engine.mark_consumed([str(path)], consumed_by="reader-seat")


def _site_metabolism_archive(root):
    chronicle = root / "chronicle"
    shard = chronicle / "insights" / "probe" / "s.jsonl"
    shard.parent.mkdir(parents=True)
    rows = [
        {
            "timestamp": "2026-01-01T00:00:00+00:00",
            "domain": "probe",
            "content": "STRESS TEST filler",
            "layer": "hypothesis",
        },
        {
            "timestamp": "2026-01-01T00:00:01+00:00",
            "domain": "probe",
            "content": "a made-up finding that stays",
            "layer": "ground_truth",
        },
    ]
    shard.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return metabolism, shard, lambda: metabolism._archive_test_artifacts_impl(chronicle)


def _site_metabolism_dedup(root):
    mirror = root / "self_model.json"
    model = {"strengths": [{"observation": "same"}, {"observation": "same"}]}
    mirror.write_text(json.dumps(model, indent=2))
    return metabolism, mirror, lambda: metabolism._dedup_self_model_impl(root)


def _fake_home(root, monkeypatch):
    home = root / "home"
    (home / ".sovereign").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


def _site_metabolism_self_model(root, monkeypatch):
    home = _fake_home(root, monkeypatch)
    mirror = home / ".sovereign" / "self_model.json"
    mirror.write_text(json.dumps({"strengths": []}, indent=2))
    args = {"action": "update", "category": "strengths", "observation": "made-up observation"}

    def act():
        assert Path.home() == home  # never the real home
        asyncio.run(metabolism.handle_metabolism_tool("self_model", args))

    return metabolism, mirror, act


def _site_metabolism_session_handoff(root, monkeypatch):
    home = _fake_home(root, monkeypatch)
    path = home / ".sovereign" / "session_handoff.json"
    path.write_text(json.dumps({"summary": "older made-up"}, indent=2))
    args = {"action": "write", "summary": "made-up summary"}

    def act():
        assert Path.home() == home  # never the real home
        asyncio.run(metabolism.handle_metabolism_tool("session_handoff", args))

    return metabolism, path, act


def _site_metabolism_retire(root, monkeypatch):
    chronicle = root / "chronicle"
    shard = chronicle / "insights" / "probe" / "s.jsonl"
    shard.parent.mkdir(parents=True)
    row = {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "domain": "probe",
        "content": "a made-up hypothesis to retire",
        "layer": "hypothesis",
    }
    shard.write_text(json.dumps(row) + "\n")
    monkeypatch.setattr(metabolism, "SOVEREIGN_ROOT", root)
    monkeypatch.setattr(metabolism, "CHRONICLE_DIR", chronicle)
    args = {"content_fragment": "made-up hypothesis", "reason": "made-up", "replaced_by": "x"}

    def act():
        asyncio.run(metabolism.handle_metabolism_tool("retire_hypothesis", args))

    return metabolism, shard, act


def _consciousness_sites():
    c = consciousness
    from datetime import datetime, timezone

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def journal(root, method):
        j = c.ConsciousnessJournal(str(root / "journal.json"))
        if method == "record_reflection":
            act = lambda: j.record_reflection(  # noqa: E731
                c.SelfReflection(
                    timestamp=now,
                    session_id="s",
                    observation="made-up",
                    pattern_type="p",
                    confidence=0.5,
                )
            )
        else:
            act = lambda: j.record_review(  # noqa: E731
                c.InteractionReview(session_id="s", duration_seconds=1.0, tool_calls_made=1)
            )
        return c, j.journal_path, act

    def collab(root, method):
        m = c.CollaborativeMemory(str(root / "collab.json"))
        if method == "record_shared_insight":
            act = lambda: m.record_shared_insight(  # noqa: E731
                c.SharedInsight(
                    insight="made-up", context="x", discovered_by="user", confidence=0.5
                )
            )
        else:
            act = lambda: m.record_breakthrough("made-up breakthrough", "s")  # noqa: E731
        return c, m.memory_path, act

    def uncertainty(root, method):
        log = c.UncertaintyLog(str(root / "uncertainty.json"))
        mid = log.mark_uncertainty(c.UncertaintyMarker("made-up", "why", 0.3))
        if method == "mark_uncertainty":
            act = lambda: log.mark_uncertainty(c.UncertaintyMarker("made-up 2", "why", 0.3))  # noqa: E731
        else:
            act = lambda: log.resolve_uncertainty(mid, "made-up resolution")  # noqa: E731
        return c, log.log_path, act

    def experiments(root, method):
        log = c.ExperimentationLog(str(root / "experiments.json"))
        eid = log.propose_experiment(c.ExperimentProposal("try", "why", "learn"))
        acts = {
            "propose_experiment": lambda: log.propose_experiment(
                c.ExperimentProposal("try 2", "why", "learn")
            ),
            "complete_experiment": lambda: log.complete_experiment(eid, "made-up results"),
            "_update_status": lambda: log._update_status(eid, "approved"),
            "_add_note": lambda: log._add_note(eid, "made-up note"),
        }
        return c, log.log_path, acts[method]

    return {
        "journal.record_reflection": lambda r: journal(r, "record_reflection"),
        "journal.record_review": lambda r: journal(r, "record_review"),
        "collab.record_shared_insight": lambda r: collab(r, "record_shared_insight"),
        "collab.record_breakthrough": lambda r: collab(r, "record_breakthrough"),
        "uncertainty.mark_uncertainty": lambda r: uncertainty(r, "mark_uncertainty"),
        "uncertainty.resolve_uncertainty": lambda r: uncertainty(r, "resolve_uncertainty"),
        "experiments.propose_experiment": lambda r: experiments(r, "propose_experiment"),
        "experiments.complete_experiment": lambda r: experiments(r, "complete_experiment"),
        "experiments._update_status": lambda r: experiments(r, "_update_status"),
        "experiments._add_note": lambda r: experiments(r, "_add_note"),
    }


_SIMPLE_SITES = {
    "memory.remember": _site_remember,
    "spiral.save_spiral_state": _site_spiral,
    "compaction_memory._save": _site_compaction,
    "daemons.base._save_state": _site_daemon_state,
    "signal_ledger._write_scan_marker": _site_scan_marker,
    "connectivity_tools.stack_write_check[cleanup]": _site_connectivity_cleanup,
    "reflections.ack_reflection": _site_reflection_ack,
    "bridge_core._save_proposal": _site_bridge_proposal,
    "openai_bridge._save_proposal": _site_openai_proposal,
    "metabolism._archive_test_artifacts_impl": _site_metabolism_archive,
    "metabolism._dedup_self_model_impl": _site_metabolism_dedup,
    **_consciousness_sites(),
}
_MONKEYPATCHED_SITES = {
    "post_fix_tools.save_watch": _site_post_fix,
    "metabolism[self_model]": _site_metabolism_self_model,
    "metabolism[session_handoff]": _site_metabolism_session_handoff,
    "metabolism[retire_hypothesis]": _site_metabolism_retire,
}
SITES = sorted([*_SIMPLE_SITES, *_MONKEYPATCHED_SITES])


def _setup(name, root, monkeypatch):
    if name in _SIMPLE_SITES:
        return _SIMPLE_SITES[name](root)
    return _MONKEYPATCHED_SITES[name](root, monkeypatch)


def _snapshot(path: Path) -> dict[str, bytes]:
    """The target's bytes, or every file under it when it is a directory."""
    if path.is_dir():
        return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}
    return {path.name: path.read_bytes()} if path.exists() else {}


@pytest.mark.parametrize("name", SITES)
def test_a_failed_rewrite_leaves_the_stored_file_and_fails_loudly(name, tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    module, target, act = _setup(name, root, monkeypatch)
    before = _snapshot(target)

    # The file's bytes at the moment of the rewrite (a site may append first,
    # as the write check does): that is what a failed rewrite must leave.
    at_rewrite: list[tuple[Path, bytes | None]] = []
    real_replace = module.replace_file_atomically

    def recording_replace(path, *args, **kwargs):
        p = Path(path)
        at_rewrite.append((p, p.read_bytes() if p.exists() else None))
        return real_replace(path, *args, **kwargs)

    monkeypatch.setattr(module, "replace_file_atomically", recording_replace)
    real_open = builtins.open
    hits: list[object] = []

    def faulty_open(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        if isinstance(file, int) and ("w" in mode) and "a" not in mode:
            hits.append(file)
            return _HalfWriter(f)
        return f

    monkeypatch.setattr(builtins, "open", faulty_open)
    with pytest.raises(OSError, match="injected"):
        act()
    monkeypatch.setattr(builtins, "open", real_open)

    assert hits, "the injection never fired: this test proved nothing"
    assert len(at_rewrite) == 1, at_rewrite
    path, pre = at_rewrite[0]
    assert (path.read_bytes() if path.exists() else None) == pre
    if pre is not None and path == target:
        assert pre == before[target.name] or name.startswith("connectivity"), name
    parent = target if target.is_dir() else target.parent
    assert not list(parent.rglob(f"*{TEMP_SUFFIX}")), "a temporary file was left"


def test_marking_a_handoff_consumed_leaves_it_whole_when_the_write_fails(tmp_path, monkeypatch):
    # mark_consumed has always swallowed OSError per file (its count says what
    # landed). Before: the swallowed failure left the handoff EMPTIED. Now it is
    # left whole and unconsumed, and the count says 0.
    _module, path, act = _site_handoff_consumed(tmp_path)
    before = path.read_bytes()
    real_open = builtins.open

    def faulty_open(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        return _HalfWriter(f) if isinstance(file, int) and "w" in mode else f

    monkeypatch.setattr(builtins, "open", faulty_open)
    assert act() == 0
    monkeypatch.setattr(builtins, "open", real_open)
    assert path.read_bytes() == before
    assert _temps_in(path.parent) == []


@pytest.mark.parametrize("name", [*SITES, "handoff.mark_consumed"])
def test_a_rewrite_writes_the_bytes_the_old_write_wrote(name, tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    if name == "handoff.mark_consumed":
        module, target, act = _site_handoff_consumed(root)
    else:
        module, target, act = _setup(name, root, monkeypatch)
    pairs = _tee(monkeypatch, module, tmp_path / "shadow")
    act()
    _assert_teed(pairs)
    assert any(real == target or target in real.parents for real, _ in pairs), (pairs, target)
    for real, _shadow in pairs:  # never outside this test's root
        assert Path(os.path.realpath(real)).is_relative_to(Path(os.path.realpath(root))), real


@pytest.mark.parametrize(
    "cls,attr",
    [
        ("ConsciousnessJournal", "journal_path"),
        ("CollaborativeMemory", "memory_path"),
        ("UncertaintyLog", "log_path"),
        ("ExperimentationLog", "log_path"),
    ],
)
def test_a_failed_first_write_of_a_consciousness_log_leaves_no_file(
    cls, attr, tmp_path, monkeypatch
):
    # The first write is guarded by exists(): a torn first file would stay
    # torn forever (every later read fails on it). Now it is all or nothing.
    path = tmp_path / "log.json"
    real_open = builtins.open

    def faulty_open(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        return _HalfWriter(f) if isinstance(file, int) and "w" in mode else f

    monkeypatch.setattr(builtins, "open", faulty_open)
    with pytest.raises(OSError, match="injected"):
        getattr(consciousness, cls)(str(path))
    monkeypatch.setattr(builtins, "open", real_open)
    assert not path.exists()
    assert _temps_in(tmp_path) == []
    obj = getattr(consciousness, cls)(str(path))
    assert json.loads(getattr(obj, attr).read_text())["created"]


# ── 3. the thread resolve paths against the base commit's own code ──────────

_RESOLVE_SCRIPT = textwrap.dedent(
    """
    import json, sys
    from datetime import datetime, timezone
    from pathlib import Path
    import sovereign_stack.memory as m

    FIXED = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc)

    class Frozen(m.datetime):
        @classmethod
        def now(cls, tz=None):
            return FIXED if tz else FIXED.replace(tzinfo=None)

    m.datetime = Frozen
    root, how, tid = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    mem = m.ExperientialMemory(root=str(root / "chronicle"))
    if how == "resolve_thread":
        out = mem.resolve_thread("probe", "question beta", "made-up answer", session_id="s")
    else:
        out = mem.resolve_thread_by_id(tid, "made-up answer", session_id="s")
    assert out, "nothing was resolved"
    print(m.__file__)
    """
)


def _base_tree(tmp_path: Path) -> Path | None:
    try:
        subprocess.run(
            ["git", "-C", str(REPO), "cat-file", "-e", f"{BASE_COMMIT}^{{commit}}"],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    base = tmp_path / "base"
    base.mkdir()
    archive = subprocess.run(
        ["git", "-C", str(REPO), "archive", BASE_COMMIT, "src"],
        check=True,
        capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(base)], input=archive, check=True)
    return base / "src"


@pytest.mark.parametrize("how", ["resolve_thread", "resolve_thread_by_id"])
def test_thread_resolve_bytes_equal_the_base_commits(how, tmp_path):
    base_src = _base_tree(tmp_path)
    if base_src is None:
        pytest.skip(f"base commit {BASE_COMMIT} is not in this repository")
    # One fixed shard, written once, copied into two identical roots.
    seed_root = tmp_path / "seed"
    _mem, shard, tid = _seed_threads(seed_root)
    seed = shard.read_bytes()
    results = {}
    for label, src in (("base", base_src), ("new", REPO / "src")):
        root = tmp_path / label
        (root / "chronicle" / "open_threads").mkdir(parents=True)
        (root / "chronicle" / "open_threads" / "probe.jsonl").write_bytes(seed)
        # The owner's zone is pinned so the one intended difference below is
        # known exactly (Local Time Law, part 3).
        env = {**os.environ, "PYTHONPATH": str(src), "SOVEREIGN_LOCAL_TZ": "America/New_York"}
        done = subprocess.run(
            [sys.executable, "-c", _RESOLVE_SCRIPT, str(root), how, tid],
            env=env,
            capture_output=True,
            text=True,
            cwd=str(tmp_path),
        )
        assert done.returncode == 0, done.stderr
        assert Path(done.stdout.strip().splitlines()[-1]).is_relative_to(src), done.stdout
        results[label] = (root / "chronicle" / "open_threads" / "probe.jsonl").read_bytes()
    assert results["base"] != seed, "the base code resolved nothing: this test proved nothing"
    # ONE INTENDED DIFFERENCE since the Local Time Law's part 3 (2026-12-02):
    # resolved_at is the owner's local time with its offset, where the base
    # wrote UTC. Same frozen moment, two spellings; every other byte is equal.
    base_stamp = b'"resolved_at": "2026-01-02T03:04:05.678901+00:00"'
    new_stamp = b'"resolved_at": "2026-01-01T22:04:05.678901-05:00"'
    assert base_stamp in results["base"] and new_stamp in results["new"]
    assert results["new"].replace(new_stamp, base_stamp) == results["base"]
