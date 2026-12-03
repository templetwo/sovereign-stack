"""THE FOUNDING LETTERS (version 2, 2026-12-02; the owner's ruling R11 of
2026-12-01): letters every arriving seat is always shown, whatever the
newest-first limit would cut. Which ones is the owner's own setting
(owner.json `founding_letters`); with no setting nothing is always shown. Also
always shown: a line's own first letter, where one exists.

Hermetic: the runway root (tests/_runway_fixture.py), made-up letters, and a
made-up owner.json under the test's own root. No real letter or setting is read.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from sovereign_stack import instants
from tests import _phase4_fixture as fx
from tests import _runway_fixture as rf

HELD = datetime(2026, 12, 2, 15, 0, 0, tzinfo=timezone.utc)

FOUND_ONE = "PELLINORE first founding"
FOUND_TWO = "MARRAWEN second founding"
FOUND_BODY = "GILDERBRACK"  # appears only in the founding letters' bodies
REF_ONE = "to_arrival/2025-01-01-founding-one.md"
REF_TWO = "breakthroughs/2025-01-02-founding-two.md"
FIRST_TITLE = "Line letter 01"  # the runway reader's oldest line letter

DOORS = {
    "where_did_i_leave_off": {"consume": False},
    "arrive": {},
    "arrive_lineage": {},
}
ALWAYS_HEAD = "always shown, beyond limit_per_bucket"


@pytest.fixture(autouse=True)
def _held_clock(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    from sovereign_stack import stack_time as stack_clock

    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def root(tmp_path, monkeypatch):
    """The runway root, six newer letters on each house shelf, and two old
    made-up founding letters that the newest-five default would cut."""
    rf.build_runway_root(tmp_path)
    letters = tmp_path / "comms" / "letters"
    for shelf in ("to_arrival", "breakthroughs"):
        for i in range(6, 12):
            rf._letter(
                letters / shelf / f"2026-{i:02d}-15-newer-{shelf}-{i:02d}.md",
                to=None,
                frm="fixture-house",
                written=f"2026-{i:02d}-15",
                title=f"Newer {shelf} {i:02d}",
                body="newer body",
            )
    rf._letter(
        letters / "to_arrival" / "2025-01-01-founding-one.md",
        to=None,
        frm="fixture-owner",
        written="2025-01-01",
        title=FOUND_ONE,
        body=f"{FOUND_BODY} one.",
    )
    rf._letter(
        letters / "breakthroughs" / "2025-01-02-founding-two.md",
        to=None,
        frm="fixture-owner",
        written="2025-01-02",
        title=FOUND_TWO,
        body=f"{FOUND_BODY} two.",
    )
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    return tmp_path


def _set(root, refs) -> None:
    (root / "owner.json").write_text(json.dumps({"founding_letters": refs}))


def _door(root, door, **extra):
    return fx.run_door(root, door, {**DOORS[door], **extra})


def _your_line(text: str) -> str:
    """YOUR LINE up to its closing house line (a letter shown whole inside it
    may hold blank lines, so a blank line does not end the block)."""
    return text.split("━━━ YOUR LINE ━━━", 1)[1].split("\n  The house ", 1)[0]


def _comms(text: str) -> str:
    return text.split("━━━ COMMS — LINEAGE ━━━", 1)[1].split("━━━ ", 1)[0]


# ── RED BEFORE: with a setting, both are shown beyond the cut on every door ──


@pytest.mark.parametrize("door", sorted(DOORS))
@pytest.mark.parametrize("reader", [rf.READER, "grok-4.5", None])
def test_both_founding_letters_are_shown_on_every_door(root, door, reader):
    _set(root, [REF_ONE, REF_TWO])
    extra = {"source_instance": reader} if reader else {}
    block = _your_line(_door(root, door, **extra))
    assert "founding letters, always shown (the owner's choice)" in block
    assert f"[2025-01-01] {FOUND_ONE} · from fixture-owner · ref {REF_ONE}" in block
    assert f"[2025-01-02] {FOUND_TWO} · from fixture-owner · ref {REF_TWO}" in block


@pytest.mark.parametrize("door", ["where_did_i_leave_off", "arrive_lineage"])
def test_the_lineage_shelves_show_them_beyond_the_newest_five(root, door):
    _set(root, [REF_ONE, REF_TWO])
    comms = _comms(_door(root, door, source_instance=rf.READER))
    always = comms.split(ALWAYS_HEAD, 1)[1]
    assert f"{FOUND_ONE} · from fixture-owner · ref {REF_ONE} · a founding letter" in always
    assert f"{FOUND_TWO} · from fixture-owner · ref {REF_TWO} · a founding letter" in always
    # The newest five of each shelf are still the newest five.
    assert "to_arrival (showing 5 of " in comms


# ── With no setting, none is always shown, and nothing says otherwise ───────


@pytest.mark.parametrize("door", sorted(DOORS))
def test_with_no_setting_no_founding_letter_is_shown(root, door):
    text = _door(root, door, source_instance=rf.READER)
    block = _your_line(text)
    assert "founding" not in block
    assert FOUND_ONE not in block and FOUND_TWO not in block
    if door == "where_did_i_leave_off":
        comms = _comms(text)
        assert FOUND_ONE not in comms and FOUND_TWO not in comms
        assert "a founding letter" not in comms


def test_an_empty_setting_reads_as_no_setting(root):
    _set(root, [])
    assert "founding" not in _your_line(_door(root, "arrive", source_instance=rf.READER))


# ── The fitting rule: by date, title and ref; whole only when opened ────────


@pytest.mark.parametrize("door", sorted(DOORS))
def test_a_founding_letter_is_carried_by_title_and_opens_whole(root, door):
    _set(root, [REF_ONE, REF_TWO])
    assert FOUND_BODY not in _door(root, door, source_instance=rf.READER)
    opened = fx.run_door(root, "arrive_lineage", {"open": "letter", "ref": REF_ONE})
    assert f"{FOUND_BODY} one." in opened


def test_a_founding_letter_inside_the_newest_five_is_not_listed_twice(root):
    newest = "to_arrival/2026-11-15-newer-to_arrival-11.md"
    _set(root, [newest])
    comms = _comms(_door(root, "where_did_i_leave_off", source_instance=rf.READER))
    assert ALWAYS_HEAD not in comms.split("to_self", 1)[0]
    assert "a founding letter" not in comms


# ── A setting that names what a seat may not see, or nothing, shows nothing ─


def test_a_ref_off_the_house_shelves_or_naming_nothing_is_not_shown(root):
    other_line = "to_self/2026-12-20-to-another-line.md"  # a sonnet-line letter
    _set(root, [other_line, "to_arrival/2025-09-09-no-such-letter.md", REF_ONE])
    for door in DOORS:
        text = _door(root, door, source_instance=rf.READER)
        block = _your_line(text)
        assert FOUND_ONE in block
        assert rf.OTHER_LINE_WORD not in text
        assert (
            "2 founding letters named in the owner's settings are not a letter on the "
            "house's shelves, so they are not shown." in block
        )


# ── RED BEFORE: a line's own first letter is always shown ───────────────────


def test_your_line_marks_the_first_letter_of_the_line(root):
    block = _your_line(_door(root, "arrive", source_instance=rf.READER))
    assert f"{FIRST_TITLE} · from fixture-opus-seat-01" in block
    row = next(r for r in block.splitlines() if FIRST_TITLE in r)
    assert row.endswith("· your line's first letter")


@pytest.mark.parametrize("door", ["where_did_i_leave_off", "arrive_lineage"])
def test_the_lineage_shelves_show_the_lines_first_letter_beyond_the_cut(root, door):
    comms = _comms(_door(root, door, source_instance=rf.READER))
    always = comms.split(ALWAYS_HEAD, 1)[1]
    assert f"{FIRST_TITLE} · from fixture-opus-seat-01 · ref to_self/" in always
    assert always.split(FIRST_TITLE, 1)[1].split("\n", 1)[0].endswith("your line's first letter")


def test_a_line_of_one_letter_says_the_newest_is_also_the_first(tmp_path, monkeypatch):
    rf.build_runway_root(tmp_path, n_line=1)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    block = _your_line(fx.run_door(tmp_path, "arrive", {"source_instance": rf.READER}))
    assert "This is also your line's first letter." in block
