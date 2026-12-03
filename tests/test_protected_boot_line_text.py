"""
The protected-records boot line says what the code does today (2026-12-01).

The line used to describe a way of opening a protected record (a short
threshold, opened on consent or declined) through three tools the server
retired on 2026-09-06. These tests hold the corrected text to the facts:

- the shape is unchanged: the same header and three lines, body on one line;
- the count is stated as computed (collect_protected_drawer);
- neither body names a retired drawer tool or repeats the old instruction;
- neither body carries anything from a designated record;
- neither body is scored as an error by the watcher's own word scan
  (nape_daemon._result_has_error_word), since the text is printed at a door.

Offline, temporary roots, made-up records with made-up words only.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.nape_daemon import _result_has_error_word
from sovereign_stack.protected import (
    collect_protected_drawer,
    designate_protected,
    protected_boot_line,
    render_protected_boot_line,
)
from sovereign_stack.provenance import derive_claim_id

# The header as it stood on the starting commit; it must not change.
HEADER = "━━━ PROTECTED RECORDS (the coupled drawer) ━━━"

RETIRED_TOOL_NAMES = (
    "list_protected_thresholds",
    "open_protected_record",
    "decline_protected_record",
)

# Words of the old instruction. None of them describes anything that exists.
OLD_INSTRUCTION_WORDS = (
    "threshold",
    "consent",
    "decline",
    "two-word",
    "open one",
    "open via",
    "openable",
    "subject/emotion/datetime",
)

# Made-up records: nonsense words, so any leak is unmistakable.
FAKE = [
    {
        "content": "qqplover marmalade lantern body text one",
        "stakes": "qqstakes heron weight prose one",
        "subject": "qqsubjone",
        "emotion": "qqemoone",
    },
    {
        "content": "qqgranite teapot orchard body text two",
        "stakes": "qqstakes otter weight prose two",
        "subject": "qqsubjtwo",
        "emotion": "qqemotwo",
    },
]


def _designate_two(root: Path) -> None:
    mem = ExperientialMemory(root=str(root))
    for i, rec in enumerate(FAKE):
        path = mem.record_insight(
            domain="qqdomain", content=rec["content"], intensity=0.9, layer="ground_truth"
        )
        entry = json.loads(Path(path).read_text().splitlines()[-1])
        archive = mem.archive_exchange(
            content=rec["stakes"], source="made-up", descriptor="stakes", vector_id=f"v{i}"
        )
        designate_protected(
            claim_ref=derive_claim_id(entry),
            stakes_archive_id=archive["archive_id"],
            designated_by="Anthony",
            chronicle_root=str(root),
            subject=rec["subject"],
            emotion=rec["emotion"],
        )


@pytest.fixture
def empty_root(tmp_path: Path) -> Path:
    root = tmp_path / "chronicle"
    root.mkdir()
    return root


@pytest.fixture
def two_root(tmp_path: Path) -> Path:
    root = tmp_path / "chronicle"
    _designate_two(root)
    return root


def _shape(lines: list[str]) -> None:
    assert isinstance(lines, list)
    assert len(lines) == 3
    assert lines[0] == HEADER
    assert lines[2] == ""
    assert lines[1].startswith("  ")
    assert "\n" not in lines[1]


def _clean(blob: str) -> None:
    low = blob.lower()
    for name in RETIRED_TOOL_NAMES:
        assert name not in blob, name
    for word in OLD_INSTRUCTION_WORDS:
        assert word not in low, word
    for rec in FAKE:
        for value in rec.values():
            assert value not in blob, value
    assert not _result_has_error_word(blob), blob


def test_zero_records_shape_count_and_words(empty_root: Path):
    assert collect_protected_drawer(empty_root) == 0
    lines = protected_boot_line(empty_root)
    _shape(lines)
    assert "names no protected record" in lines[1]
    assert "0 protected" not in lines[1]
    _clean(lines[1])
    _clean("\n".join(lines))


def test_two_records_shape_count_and_words(two_root: Path):
    assert collect_protected_drawer(two_root) == 2
    lines = protected_boot_line(two_root)
    _shape(lines)
    assert "names 2 protected records." in lines[1]
    assert "only together with its stakes" in lines[1]
    _clean(lines[1])
    _clean("\n".join(lines))


@pytest.mark.parametrize("count", [0, 1, 2, 7])
def test_rendered_bodies_for_counts(count: int):
    lines = render_protected_boot_line(count)
    _shape(lines)
    _clean("\n".join(lines))
    if count == 1:
        assert "names 1 protected record." in lines[1]
    elif count > 1:
        assert f"names {count} protected records." in lines[1]


def test_unreadable_list_is_never_zero_and_gets_its_own_text(two_root: Path):
    # Replaces test_unreadable_list_reads_as_zero_and_the_zero_body_says_so,
    # which pinned the hole (count 0, zero body) as it stood on bdbd2f8. Since
    # the protected-list-unreadable build, a list that exists and cannot be
    # opened is not read as empty: the count is PROTECTED_LIST_UNREADABLE and
    # the third text prints, never the zero body or the count body.
    import os
    import stat

    from sovereign_stack.protected import PROTECTED_LIST_UNREADABLE

    ledger = two_root / "protected.jsonl"
    assert ledger.exists()
    if os.geteuid() == 0:
        pytest.skip("root ignores file modes")
    old_mode = stat.S_IMODE(ledger.stat().st_mode)
    ledger.chmod(0)
    try:
        assert collect_protected_drawer(two_root) == PROTECTED_LIST_UNREADABLE
        lines = protected_boot_line(two_root)
    finally:
        ledger.chmod(old_mode)
    _shape(lines)
    assert "could not read the protected list at this root whole" in lines[1]
    assert "names no protected record" not in lines[1]
    assert "names 2" not in lines[1]
    assert "0" not in lines[1]
    assert "protected.jsonl under the chronicle folder" in lines[1]
    _clean("\n".join(lines))


def test_body_says_a_zero_is_not_proof(empty_root: Path):
    # An absent list also reads as 0, so the zero body must not state a
    # confident negative.
    body = protected_boot_line(empty_root)[1].lower()
    assert "drawer is empty" not in body
    assert "not proof" in body
