"""The "replaced by" ledger says when it is damaged or missing (finalize_read).

provenance.load_supersessions skips an unreadable ledger line in silence and
returns [] for a ledger that is gone, and finalize_read's stage A folded
whatever came back. So one torn line, or a deleted file, let an entry that was
replaced come back as current, with nothing said. These tests pin:

  - DAMAGED: one warning per read with the count; each returned entry a copy
    carrying the derived keys; recall's envelope names it in partial_reasons;
    the readable records still retire their entries; the read succeeds.
  - CLEAN: no warning, no key, entries equal to the old fold's output.
  - NO LEDGER, NEVER SUPERSEDED: silent, entries exactly as stored.
  - NO LEDGER, BREADCRUMB PRESENT: announced as missing.

All content is made up; every root is a temporary path. An empty
protected.jsonl is created so the protected step's own absent-list key
(f4710dc) does not mix into these reads.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from sovereign_stack import provenance
from sovereign_stack.memory import ExperientialMemory, finalize_read, load_entries
from sovereign_stack.provenance import derive_claim_id

STATE = "_supersession_ledger_state"
LINES = "_supersession_ledger_unreadable_lines"
LOGGER = "sovereign_stack.memory"


@pytest.fixture
def mem(tmp_path: Path) -> ExperientialMemory:
    m = ExperientialMemory(root=str(tmp_path / "chronicle"))
    (m.root / "protected.jsonl").parent.mkdir(parents=True, exist_ok=True)
    (m.root / "protected.jsonl").write_text("")
    return m


def _last_line(path) -> dict:
    return json.loads(Path(str(path).split(" ")[0]).read_text().splitlines()[-1])


def _seed(mem: ExperientialMemory) -> dict:
    """old -> replaced by new; plus one bystander. Returns the three claim ids."""
    old = _last_line(
        mem.record_insight(domain="fixture-ledger", content="an old made-up claim", intensity=0.5)
    )
    other = _last_line(
        mem.record_insight(
            domain="fixture-ledger", content="a bystander made-up claim", intensity=0.5
        )
    )
    new = _last_line(
        mem.record_insight(
            domain="fixture-ledger",
            content="a newer made-up claim that replaces the old one",
            intensity=0.5,
            supersedes=[derive_claim_id(old)],
            carry_forward_summary="carries the made-up point forward",
        )
    )
    assert new.get("supersedes") == [derive_claim_id(old)]
    return {
        "old": derive_claim_id(old),
        "other": derive_claim_id(other),
        "new": derive_claim_id(new),
    }


def _by_id(entries) -> dict:
    return {derive_claim_id(e): e for e in entries}


def _warnings(caplog) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER
        and r.levelno == logging.WARNING
        and "supersession ledger" in r.getMessage()
    ]


def _store_bytes(root: Path) -> dict:
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*.jsonl")) if p.is_file()}


# ── DAMAGED ──────────────────────────────────────────────────────────────────


def test_damaged_ledger_warns_marks_and_still_applies_good_records(mem, caplog):
    ids = _seed(mem)
    ledger = mem.root / "supersessions.jsonl"
    with open(ledger, "ab") as f:
        f.write(b"{this line is torn\n")
        f.write(b'{"action": "not-an-action", "superseded_id": "x"}\n')
        f.write(b"\xff\xfe not utf-8\n")
    before = _store_bytes(mem.root)

    caplog.set_level(logging.WARNING, logger=LOGGER)
    entries = load_entries(mem.root)

    warns = _warnings(caplog)
    assert len(warns) == 1, warns
    assert "3 unreadable line(s)" in warns[0]
    assert "may be shown as current" in warns[0]
    by = _by_id(entries)
    assert set(by) == {ids["old"], ids["other"], ids["new"]}
    for e in entries:
        assert e[STATE] == "damaged"
        assert e[LINES] == 3
    # The readable record still retires its entry.
    assert by[ids["old"]]["_superseded_by"] == ids["new"]
    # exclude_superseded still drops it.
    kept = finalize_read(_raw(mem.root), mem.root, exclude_superseded=True)
    assert ids["old"] not in _by_id(kept)
    # Nothing on disk changed; claim ids are untouched by the derived keys.
    assert _store_bytes(mem.root) == before
    assert {derive_claim_id(e) for e in entries} == set(ids.values())


def test_damaged_ledger_in_recall_envelope(mem, caplog):
    ids = _seed(mem)
    with open(mem.root / "supersessions.jsonl", "a") as f:
        f.write("{torn\n")
    caplog.set_level(logging.WARNING, logger=LOGGER)
    env = mem.recall_insights(domain="fixture-ledger", limit=10, envelope=True)
    assert "supersession_ledger_damaged:1" in env["partial_reasons"]
    assert env["total_matched"] == 3
    assert all(i[STATE] == "damaged" and i[LINES] == 1 for i in env["items"])
    assert len(_warnings(caplog)) == 1
    # Good record still annotates.
    old = [i for i in env["items"] if derive_claim_id(i) == ids["old"]][0]
    assert old["_superseded_by"] == ids["new"]


def test_ledger_that_cannot_be_opened_is_damaged_file(mem, caplog):
    _seed(mem)
    ledger = mem.root / "supersessions.jsonl"
    ledger.rename(mem.root / "supersessions.moved")
    ledger.mkdir()  # the path exists and cannot be read as a file
    caplog.set_level(logging.WARNING, logger=LOGGER)
    env = mem.recall_insights(domain="fixture-ledger", limit=10, envelope=True)
    assert "supersession_ledger_damaged:file" in env["partial_reasons"]
    assert all(i[STATE] == "damaged" and i[LINES] is None for i in env["items"])
    warns = _warnings(caplog)
    assert len(warns) == 1 and "could not be read at all" in warns[0]


def test_reader_returns_same_records_as_load_supersessions(mem):
    _seed(mem)
    ledger = mem.root / "supersessions.jsonl"
    with open(ledger, "a") as f:
        f.write("[1, 2]\n\n   \n")
    read = provenance.read_supersession_ledger(ledger)
    assert read.records == provenance.load_supersessions(ledger)
    assert read.present and read.unreadable_lines == 1 and read.damaged


# ── CLEAN ────────────────────────────────────────────────────────────────────


def _old_fold(entries: list[dict], root: Path) -> list[dict]:
    """Stage A exactly as 5beb08c wrote it, for the byte-for-byte comparison."""
    records = provenance.load_supersessions(root / "supersessions.jsonl")
    if records:
        fold = provenance.fold_supersessions(records)
        if fold:
            return provenance.annotate_superseded(entries, fold)
    return entries


def _raw(root: Path) -> list[dict]:
    return [e for e, _f, loc in provenance.iter_chronicle_entries(root) if loc == "insights"]


def test_clean_ledger_reads_as_before(mem, caplog):
    _seed(mem)
    caplog.set_level(logging.WARNING, logger=LOGGER)
    got = load_entries(mem.root)
    want = _old_fold(_raw(mem.root), mem.root)
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
    assert all(STATE not in e for e in got)
    assert _warnings(caplog) == []
    env = mem.recall_insights(domain="fixture-ledger", limit=10, envelope=True)
    assert env["partial_reasons"] == []


def test_clean_ledger_report(mem):
    _seed(mem)
    report: dict = {}
    finalize_read(_raw(mem.root), mem.root, ledger_report=report)
    assert report == {"state": "clean", "unreadable_lines": 0}


# ── NO LEDGER ────────────────────────────────────────────────────────────────


def test_no_ledger_on_a_store_that_never_superseded_is_silent(mem, caplog):
    mem.record_insight(domain="fixture-ledger", content="a made-up claim", intensity=0.5)
    mem.record_insight(domain="fixture-ledger", content="another made-up claim", intensity=0.5)
    assert not (mem.root / "supersessions.jsonl").exists()
    caplog.set_level(logging.WARNING, logger=LOGGER)
    got = load_entries(mem.root)
    assert json.dumps(got, sort_keys=True) == json.dumps(_raw(mem.root), sort_keys=True)
    assert _warnings(caplog) == []
    env = mem.recall_insights(domain="fixture-ledger", limit=10, envelope=True)
    assert env["partial_reasons"] == []


def test_no_ledger_report_says_absent(mem):
    mem.record_insight(domain="fixture-ledger", content="a made-up claim", intensity=0.5)
    report: dict = {}
    finalize_read(_raw(mem.root), mem.root, ledger_report=report)
    assert report == {"state": "absent", "unreadable_lines": 0}


def test_missing_ledger_with_breadcrumb_is_announced(mem, caplog):
    ids = _seed(mem)
    (mem.root / "supersessions.jsonl").unlink()
    caplog.set_level(logging.WARNING, logger=LOGGER)
    entries = load_entries(mem.root)
    warns = _warnings(caplog)
    assert len(warns) == 1 and "is missing" in warns[0]
    assert all(e[STATE] == "missing" for e in entries)
    assert all(LINES not in e for e in entries)
    # The replaced entry IS shown as current (the ledger is gone): that is
    # exactly what the statement warns about.
    assert "_superseded_by" not in _by_id(entries)[ids["old"]]
    env = mem.recall_insights(domain="fixture-ledger", limit=10, envelope=True)
    assert "supersession_ledger_missing" in env["partial_reasons"]


def test_missing_sign_only_sees_entries_in_hand(mem, caplog):
    """The named limit: a read whose entries carry no breadcrumb stays silent
    even when the ledger is gone. Pinned so the limit is visible, not hidden."""
    ids = _seed(mem)
    (mem.root / "supersessions.jsonl").unlink()
    caplog.set_level(logging.WARNING, logger=LOGGER)
    only_old = [e for e in _raw(mem.root) if derive_claim_id(e) == ids["old"]]
    out = finalize_read(only_old, mem.root)
    assert _warnings(caplog) == []
    assert STATE not in out[0]
