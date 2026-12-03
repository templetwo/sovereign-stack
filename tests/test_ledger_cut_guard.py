"""An append-only ledger that has been cut is refused on the WRITE path.

The record's ledgers only ever grow: the "replaced by" ledger, the policy
registry, the handoff signatures, retirements and acted-on records, and the
thread touches. Record honesty (2026-12-01) left two shapes that still read as
clean: a ledger cut to zero bytes, and one cut cleanly at a line boundary. Both
look like a valid, shorter ledger to every reader, and an append on top of
either buries the cut for good.

So under the ledger's write lock, before it appends, a process compares the
ledger's size with the size it last left it at (after its own last write, or
its last check on the write path) and refuses, naming the file, when the ledger
is smaller. The read path is not changed here. Each case below writes through
the real API, cuts the file, and writes again.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sovereign_stack import provenance
from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.policies import PolicyRegistry
from sovereign_stack.record_lock import LedgerCutError

FULL_ID = "a" * 64
OTHER_ID = "b" * 64


def _supersession(tmp_path: Path):
    ledger = tmp_path / "chronicle" / "supersessions.jsonl"

    def write(i: int) -> None:
        record = provenance.build_supersession_record(
            action="retire", superseded_id=format(i, "064x"), reason=f"made-up {i}"
        )
        provenance.append_supersession(ledger, record)

    return ledger, write


def _policies(tmp_path: Path):
    reg = PolicyRegistry(tmp_path / "policies" / "policies.jsonl")

    def write(i: int) -> None:
        reg.set_policy(statement=f"made-up policy {i}", domain="made-up", set_by="made-up-human")

    return reg.policies_path, write


def _handoffs(tmp_path: Path, ledger: str):
    engine = HandoffEngine(root=str(tmp_path))
    paths = [
        engine.write(note=f"made-up handoff {i}", source_instance="seat-a", source_session_id="s")[
            "_path"
        ]
        for i in range(4)
    ]

    def write(i: int) -> None:
        if ledger == "signatures":
            engine.sign(paths[i], signer="reader-b")
        elif ledger == "retirements":
            engine.retire(paths[i], retired_by="reader-b", reason=f"made-up reason {i}")
        else:
            engine.mark_acted_on(paths[i], consumed_by="reader-b", what_was_done=f"made-up {i}")

    return engine.root / f"{ledger}.jsonl", write


def _touches(tmp_path: Path):
    mem = ExperientialMemory(root=str(tmp_path / "chronicle"))

    def write(i: int) -> None:
        mem.touch_thread(thread_id=f"thread-{i}", note=f"made-up touch {i}", instance_id="seat-a")

    return mem.thread_touches_file, write


LEDGERS = {
    "supersessions": _supersession,
    "policies": _policies,
    "signatures": lambda p: _handoffs(p, "signatures"),
    "retirements": lambda p: _handoffs(p, "retirements"),
    "acted_on": lambda p: _handoffs(p, "acted_on"),
    "thread_touches": _touches,
}


def _cut_to_zero(path: Path) -> None:
    os.truncate(path, 0)


def _cut_at_a_line(path: Path) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(lines[:-1]))


CUTS = {"zero bytes": _cut_to_zero, "at a line boundary": _cut_at_a_line}


@pytest.mark.parametrize("cut", sorted(CUTS))
@pytest.mark.parametrize("ledger", sorted(LEDGERS))
def test_a_cut_ledger_is_refused_on_write_with_the_file_named(tmp_path, ledger, cut):
    path, write = LEDGERS[ledger](tmp_path)
    write(0)
    write(1)
    CUTS[cut](path)
    after_cut = path.read_bytes()

    with pytest.raises(LedgerCutError) as info:
        write(2)

    message = str(info.value)
    assert str(path) in message
    assert "Nothing was appended" in message
    if cut == "zero bytes":
        assert "zero bytes" in message
    assert path.read_bytes() == after_cut, "the refused write changed the ledger"


@pytest.mark.parametrize("ledger", sorted(LEDGERS))
def test_an_uncut_ledger_keeps_taking_appends(tmp_path, ledger):
    path, write = LEDGERS[ledger](tmp_path)
    for i in range(3):
        write(i)
    assert len(path.read_text().splitlines()) == 3


def test_growth_by_another_writer_is_not_a_cut(tmp_path):
    """Another process appending between two of this process's writes only
    makes the ledger longer; that is never refused."""
    path, write = _supersession(tmp_path)
    write(0)
    with open(path, "a", encoding="utf-8") as f:
        f.write(path.read_text().splitlines()[0] + "\n")
    write(1)
    assert len(path.read_text().splitlines()) == 3


def test_a_missing_ledger_is_made_again_as_before(tmp_path):
    """OPEN CHOICE, built narrow: a ledger that is GONE is not one of the two
    named shapes, so it is recreated by the next append as it always was."""
    path, write = _supersession(tmp_path)
    write(0)
    path.unlink()
    write(1)
    assert len(path.read_text().splitlines()) == 1


def test_a_process_that_never_wrote_it_does_not_judge_it(tmp_path):
    """OPEN CHOICE, built narrow: the comparison is with what THIS process last
    saw on its write path. A ledger already cut before this process first
    touched it is taken as it stands."""
    path, write = _supersession(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("")
    write(0)
    assert len(path.read_text().splitlines()) == 1


def test_record_insight_refuses_a_cut_ledger_before_writing_the_entry(tmp_path):
    """record_insight with supersedes= writes the entry, then the ledger. A cut
    ledger must be refused BEFORE the entry lands: an entry without its ledger
    record would dedup on retry and never get one."""
    mem = ExperientialMemory(root=str(tmp_path / "chronicle"))
    for content in ("entry a", "entry b"):
        mem.record_insight(domain="d", content=content, session_id="s")
    shard = tmp_path / "chronicle" / "insights" / "d" / "s.jsonl"
    rows = [json.loads(line) for line in shard.read_text().splitlines()]
    a_id, b_id = (provenance.derive_claim_id(r) for r in rows)
    mem.record_insight(
        domain="d",
        content="replaces a",
        session_id="s",
        supersedes=[a_id],
        carry_forward_summary="a still dates the start",
    )
    os.truncate(mem.supersessions_path, 0)
    before = shard.read_bytes()

    with pytest.raises(LedgerCutError) as info:
        mem.record_insight(
            domain="d",
            content="replaces b",
            session_id="s",
            supersedes=[b_id],
            carry_forward_summary="b still dates the middle",
        )
    assert str(mem.supersessions_path) in str(info.value)
    assert shard.read_bytes() == before, "the entry was written before the refusal"
