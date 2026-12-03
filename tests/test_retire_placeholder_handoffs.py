"""The one-time retirement of handoffs whose reader is a placeholder (H1).

Every test runs on a made-up store under tmp_path; SOVEREIGN_ROOT points there,
which is how the script (like the code) takes its root.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sovereign_stack.handoff import HandoffEngine

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "retire_placeholder_handoffs.py"


def _load():
    spec = importlib.util.spec_from_file_location("retire_placeholder_handoffs", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# (consumed_by, label). Labels are made-up words that must never reach output.
_READERS = [
    ("unknown", "alpha"),
    ("unknown", "bravo"),
    ("UNKNOWN", "charlie"),
    (" test ", "delta"),
    ("test", "echo"),
    ("none", "foxtrot"),
    ("fixture-real-seat", "golf"),
    ("another-fixture-seat", "hotel"),
    (None, "india"),
]


def _made_up_store(root: Path) -> list[Path]:
    store = root / "handoffs"
    store.mkdir(parents=True)
    paths = []
    for i, (reader, label) in enumerate(_READERS):
        rec = {
            "timestamp": f"2026-10-0{1 + i % 9}T12:00:0{i}",
            "source_instance": f"made-up-author-{label}",
            "source_session_id": f"made-up-session-{label}",
            "thread": f"made-up-thread-{label}",
            "note": f"MADE-UP-NOTE-{label.upper()} words nobody should ever print",
            "consumed_at": "2026-10-01T00:00:00" if reader is not None else None,
            "consumed_by": reader,
        }
        p = store / f"20261001T12000{i}_000000_madeupfile{label}_x_abc{i:03d}.json"
        p.write_text(json.dumps(rec, indent=2))
        paths.append(p)
    return paths


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def _run(mod, argv) -> tuple[int, str]:
    buf = io.StringIO()
    code = mod.main(argv, out=buf)
    return code, buf.getvalue()


def _no_handoff_words(text: str) -> None:
    for _reader, label in _READERS:
        assert label not in text, label
        assert label.upper() not in text, label
    assert "made-up" not in text and "madeupfile" not in text


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / ".sovereign"
    paths = _made_up_store(root)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    return root, paths


def test_dry_run_changes_nothing_and_prints_counts_only(store):
    root, _ = store
    before = _snapshot(root)
    code, out = _run(_load(), [])
    assert code == 0
    assert _snapshot(root) == before
    assert not (root / "handoffs" / "retirements.jsonl").exists()
    assert "handoffs in the store: 9" in out
    assert "whose reader is a placeholder: 6" in out
    assert "  unknown: 3 (0 already retired)" in out
    assert "  test: 2 (0 already retired)" in out
    assert "  none: 1 (0 already retired)" in out
    assert "would retire: 6" in out
    _no_handoff_words(out)


def test_dry_run_on_a_root_with_no_store_creates_nothing(tmp_path, monkeypatch):
    root = tmp_path / ".sovereign"
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    code, out = _run(_load(), [])
    assert code == 0 and "nothing to do" in out
    assert not root.exists()


def test_apply_retires_exactly_the_placeholder_ones_through_retire(store, monkeypatch):
    root, paths = store
    mod = _load()
    calls = []
    real_retire = HandoffEngine.retire

    def _spy(self, handoff_path, retired_by, reason):
        calls.append((Path(handoff_path).name, retired_by))
        return real_retire(self, handoff_path, retired_by, reason)

    monkeypatch.setattr(HandoffEngine, "retire", _spy)
    files_before = {p.name: p.read_bytes() for p in paths}

    code, out = _run(mod, ["--apply", "--by", "fixture-operator"])
    assert code == 0
    placeholders = {"unknown", "test", "none"}
    expected = {
        p.name
        for p, (reader, _) in zip(paths, _READERS, strict=True)
        if reader and reader.strip().lower() in placeholders
    }
    assert {name for name, _ in calls} == expected and len(calls) == 6
    assert {by for _, by in calls} == {"fixture-operator"}
    # The handoff files are untouched; only the retirements log was written.
    assert {p.name: p.read_bytes() for p in paths} == files_before
    assert HandoffEngine(str(root)).retired_ids() == expected
    assert "retired now: 6" in out
    assert "remaining with a placeholder reader and not retired: 0" in out
    _no_handoff_words(out)

    # The real readers' queues no longer carry them; the named ones stay.
    queue = HandoffEngine(str(root)).unsigned_by("fixture-reader", limit=100)
    assert {Path(r["_path"]).name for r in queue} == {p.name for p in paths} - expected


def test_a_second_apply_retires_none(store):
    root, _ = store
    mod = _load()
    assert _run(mod, ["--apply", "--by", "fixture-operator"])[0] == 0
    log = root / "handoffs" / "retirements.jsonl"
    rows = log.read_bytes()
    code, out = _run(mod, ["--apply", "--by", "fixture-operator"])
    assert code == 0
    assert "retired now: 0" in out
    assert "  unknown: 3 (3 already retired)" in out
    assert log.read_bytes() == rows
    _no_handoff_words(out)


@pytest.mark.parametrize("by", [None, "", "unknown", "Test"])
def test_apply_without_a_real_name_retires_nothing(store, by):
    root, _ = store
    argv = ["--apply"] + ([] if by is None else ["--by", by])
    before = _snapshot(root)
    code, out = _run(_load(), argv)
    assert code == 2 and "nothing was retired" in out
    assert _snapshot(root) == before


def test_the_script_runs_as_a_program(store):
    root, _ = store
    env = dict(os.environ, SOVEREIGN_ROOT=str(root))
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT)], capture_output=True, text=True, env=env, timeout=120
    )
    assert proc.returncode == 0, proc.stderr
    assert "would retire: 6" in proc.stdout
    _no_handoff_words(proc.stdout + proc.stderr)


# ── An empty reader is a placeholder too (2026-12-02) ───────────────────────
#
# The store refuses an empty or blank consumed_by exactly as it refuses
# "unknown" (handoff._validate_reader_identity), so a handoff stamped consumed
# by "" names no reader and sits in every queue. consumed_by None (never read)
# is never counted, and neither is "" on a handoff never stamped consumed.

_EMPTY_READERS = [
    # (consumed_by, consumed_at set?, label)
    ("unknown", True, "juliet"),
    ("test", True, "kilo"),
    ("", True, "lima"),
    ("   ", True, "mike"),
    ("", False, "november"),
    (None, False, "oscar"),
    ("fixture-real-seat", True, "papa"),
]


def _made_up_store_with_empty_readers(root: Path) -> dict[str, Path]:
    store = root / "handoffs"
    store.mkdir(parents=True)
    out = {}
    for i, (reader, consumed, label) in enumerate(_EMPTY_READERS):
        rec = {
            "timestamp": f"2026-11-0{1 + i}T12:00:0{i}",
            "source_instance": f"made-up-author-{label}",
            "source_session_id": f"made-up-session-{label}",
            "thread": f"made-up-thread-{label}",
            "note": f"MADE-UP-NOTE-{label.upper()} words nobody should ever print",
            "consumed_at": "2026-11-01T00:00:00" if consumed else None,
            "consumed_by": reader,
        }
        p = store / f"20261101T12000{i}_000000_madeupfile{label}_x_def{i:03d}.json"
        p.write_text(json.dumps(rec, indent=2))
        out[label] = p
    return out


def _no_empty_store_words(text: str) -> None:
    for _reader, _consumed, label in _EMPTY_READERS:
        assert label not in text and label.upper() not in text, label
    assert "made-up" not in text and "madeupfile" not in text


@pytest.fixture
def empty_store(tmp_path, monkeypatch):
    root = tmp_path / ".sovereign"
    paths = _made_up_store_with_empty_readers(root)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    return root, paths


def test_an_empty_reader_on_a_consumed_handoff_is_counted(empty_store):
    root, _ = empty_store
    before = _snapshot(root)
    code, out = _run(_load(), [])
    assert code == 0 and _snapshot(root) == before
    assert "  (empty): 2 (0 already retired)" in out
    assert "whose reader is a placeholder: 4" in out
    assert "would retire: 4" in out
    _no_empty_store_words(out)


def test_an_empty_reader_is_retired_and_a_never_read_handoff_is_not(empty_store):
    root, paths = empty_store
    code, out = _run(_load(), ["--apply", "--by", "fixture-operator"])
    assert code == 0, out
    retired = HandoffEngine(str(root)).retired_ids()
    assert retired == {paths[x].name for x in ("juliet", "kilo", "lima", "mike")}
    # consumed_by None (never read) and "" never stamped consumed stay live.
    assert paths["oscar"].name not in retired and paths["november"].name not in retired
    rows = [
        json.loads(line)
        for line in (root / "handoffs" / "retirements.jsonl").read_text().splitlines()
    ]
    reasons = {r["handoff_id"]: r["reason"] for r in rows}
    assert "empty string" in reasons[paths["lima"].name]
    assert "'unknown'" in reasons[paths["juliet"].name]
    _no_empty_store_words(out)


def test_after_the_earlier_run_only_the_empty_readers_are_retired(empty_store):
    """The store as the first run left it: every placeholder handoff already
    retired (as that run's own retire() call wrote it), the empty ones not."""
    root, paths = empty_store
    engine = HandoffEngine(str(root))
    for label in ("juliet", "kilo"):
        engine.retire(str(paths[label]), retired_by="fixture-earlier-run", reason="made up")
    log = root / "handoffs" / "retirements.jsonl"
    rows_before = log.read_text().splitlines()

    code, out = _run(_load(), ["--apply", "--by", "fixture-operator"])
    assert code == 0, out
    assert "retired now: 2" in out
    assert "  unknown: 1 (1 already retired)" in out
    assert "  test: 1 (1 already retired)" in out
    rows_after = log.read_text().splitlines()
    assert rows_after[: len(rows_before)] == rows_before
    new_ids = {json.loads(r)["handoff_id"] for r in rows_after[len(rows_before) :]}
    assert new_ids == {paths["lima"].name, paths["mike"].name}
    _no_empty_store_words(out)
