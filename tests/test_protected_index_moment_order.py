"""The protected index orders its rows by MOMENT, not by stamp text (R9 A).

Two made-up designations whose entry stamps sort one way as text and the
other way as moments. No real list, no real record, no file at all: the fold
is built in memory.
"""

from __future__ import annotations

from sovereign_stack import protected

# 10:00 at -05:00 is 15:00 UTC; 12:00 at +00:00 is 12:00 UTC.
# As TEXT the first sorts first ("...T10" < "...T12"); as MOMENTS the second does.
LATER_BY_MOMENT = "2026-03-01T10:00:00-05:00"
EARLIER_BY_MOMENT = "2026-03-01T12:00:00+00:00"


def _rec(cid: str, stamp: str) -> dict:
    return {
        "action": "protect",
        "claim_id": cid,
        "subject": "fixture",
        "emotion": "invented",
        "entry_timestamp": stamp,
    }


def test_text_order_and_moment_order_really_differ():
    assert LATER_BY_MOMENT < EARLIER_BY_MOMENT  # text
    from sovereign_stack.instants import stamp_instant

    assert stamp_instant(EARLIER_BY_MOMENT) < stamp_instant(LATER_BY_MOMENT)  # moments


def test_index_rows_come_in_moment_order():
    fold = {
        "a" * 64: _rec("a" * 64, LATER_BY_MOMENT),
        "b" * 64: _rec("b" * 64, EARLIER_BY_MOMENT),
    }
    rows = protected.index_protected(fold)
    assert [r["claim_id"] for r in rows] == ["b" * 64, "a" * 64]
    # The rows themselves are unchanged: the stamp text is kept as stored.
    assert [r["datetime"] for r in rows] == [EARLIER_BY_MOMENT, LATER_BY_MOMENT]


def test_same_spelling_keeps_the_old_order():
    """Where every stamp has one spelling, moment order equals text order, so
    nothing moves for such a list."""
    fold = {
        "c" * 64: _rec("c" * 64, "2026-03-02T00:00:00+00:00"),
        "d" * 64: _rec("d" * 64, "2026-03-01T00:00:00+00:00"),
    }
    rows = protected.index_protected(fold)
    assert [r["claim_id"] for r in rows] == ["d" * 64, "c" * 64]
