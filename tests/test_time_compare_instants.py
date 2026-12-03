"""
Stored timestamps compared as moments, never as text (2026-12-01).

The chronicle holds stamps in several spellings ("+00:00", "Z", "-05:00",
"-04:00", no zone at all). Text order equals time order only when every stamp
has one spelling, so reads that sorted or windowed by the text returned
entries out of time order and left entries out of date windows. These tests
pin the moment-based reading. Every store is a temporary root holding made-up
content; nothing here reads or writes the real store.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from sovereign_stack.memory import ExperientialMemory  # noqa: E402


def _put(chron: Path, domain: str, stamp, content: str, **extra) -> dict:
    d = chron / "insights" / domain
    d.mkdir(parents=True, exist_ok=True)
    row = {
        "timestamp": stamp,
        "domain": domain,
        "content": content,
        "intensity": 0.5,
        "layer": "hypothesis",
    }
    row.update(extra)
    with open(d / "t.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


@pytest.fixture()
def chron(tmp_path: Path) -> Path:
    c = tmp_path / ".sovereign" / "chronicle"
    (c / "insights").mkdir(parents=True)
    return c


def _mem(chron: Path) -> ExperientialMemory:
    return ExperientialMemory(root=str(chron))


def _contents(items) -> list[str]:
    return [i["content"] for i in items]


# A mixed store. True moments (UTC) in the comment; the content names the rank.
MIXED = [
    ("2026-11-30T19:41:17-05:00", "m3"),  # 2026-12-01 00:41:17Z
    ("2026-12-01T00:01:00Z", "m2"),  # 2026-12-01 00:01:00Z
    ("2026-11-30T20:00:00", "m4"),  # zone-less, New York: 2026-12-01 01:00Z
    ("2026-12-01T00:00:30+00:00", "m1"),  # 2026-12-01 00:00:30Z
    ("2026-07-01T21:00:00-04:00", "m0"),  # 2026-07-02 01:00Z
    ("2026-12-01T02:00:00.5+00:00", "m5"),  # 2026-12-01 02:00:00.5Z
]
TRUE_ORDER = ["m0", "m1", "m2", "m3", "m4", "m5"]


def _mixed(chron: Path) -> None:
    for i, (stamp, name) in enumerate(MIXED):
        _put(chron, f"dom{i % 3}", stamp, name)


# ── order ──────────────────────────────────────────────────────────────────


def test_oldest_is_true_time_order_in_mixed_zones(chron):
    _mixed(chron)
    got = _contents(_mem(chron).recall_insights(order="oldest", limit=50))
    assert got == TRUE_ORDER


def test_newest_is_true_time_order_in_mixed_zones(chron):
    _mixed(chron)
    got = _contents(_mem(chron).recall_insights(order="newest", limit=50))
    assert got == list(reversed(TRUE_ORDER))


def test_relevance_ties_break_by_moment(chron):
    _mixed(chron)
    got = _contents(_mem(chron).recall_insights(query="m", order="relevance", limit=50))
    assert got == list(reversed(TRUE_ORDER))


def test_equal_moments_have_a_deterministic_order(chron):
    # Same moment, three spellings, in three domains: the order must not depend
    # on directory listing order, and must be the same on every call.
    _put(chron, "zz", "2026-12-01T00:00:00Z", "a")
    _put(chron, "aa", "2026-12-01T00:00:00+00:00", "b")
    _put(chron, "mm", "2026-11-30T19:00:00-05:00", "c")
    mem = _mem(chron)
    first = _contents(mem.recall_insights(order="oldest", limit=50))
    for _ in range(3):
        assert _contents(mem.recall_insights(order="oldest", limit=50)) == first
    assert _contents(mem.recall_insights(order="newest", limit=50)) == list(reversed(first))


# ── date windows ───────────────────────────────────────────────────────────


def test_utc_window_includes_an_evening_minus_five_stamp(chron):
    # 19:41:17 New York on 11-30 is 00:41:17 UTC on 12-01. Old code: 0 rows.
    _put(chron, "d", "2026-11-30T19:41:17-05:00", "evening")
    _put(chron, "d", "2026-11-30T18:00:00-05:00", "before")
    got = _contents(_mem(chron).recall_insights(start_date="2026-12-01T00:00:00Z", limit=50))
    assert got == ["evening"]


def test_bare_local_date_includes_the_evening_and_excludes_after_midnight(chron):
    _put(chron, "d", "2026-11-30T19:41:17-05:00", "evening-offset")
    # 03:00 UTC on 12-01 is 22:00 New York on 11-30: inside the 11-30 local day.
    _put(chron, "d", "2026-12-01T03:00:00+00:00", "late-utc")
    # 05:30 UTC on 12-01 is 00:30 New York on 12-01: NOT in the 11-30 local day.
    _put(chron, "d", "2026-12-01T05:30:00+00:00", "after-local-midnight")
    # 03:00 UTC on 11-30 is 22:00 New York on 11-29: NOT in the 11-30 local day.
    _put(chron, "d", "2026-11-30T03:00:00+00:00", "previous-local-day")
    got = _contents(
        _mem(chron).recall_insights(
            start_date="2026-11-30", end_date="2026-11-30", order="oldest", limit=50
        )
    )
    assert got == ["evening-offset", "late-utc"]


def test_partial_end_bound_keeps_its_whole_unit(chron):
    _put(chron, "d", "2026-11-30T19:59:59.900000-05:00", "inside-hour")
    _put(chron, "d", "2026-11-30T20:00:00-05:00", "next-hour")
    got = _contents(_mem(chron).recall_insights(end_date="2026-11-30T19", order="oldest", limit=50))
    assert got == ["inside-hour"]


def test_bound_with_offset_is_that_moment(chron):
    _put(chron, "d", "2026-12-01T00:59:59+00:00", "a")
    _put(chron, "d", "2026-11-30T20:00:00-05:00", "b")  # 01:00Z
    got = _contents(
        _mem(chron).recall_insights(
            start_date="2026-11-30T20:00:00-05:00",
            end_date="2026-12-01T01:00:00.000000Z",
            limit=50,
        )
    )
    assert got == ["b"]


def test_unreadable_bound_is_refused_before_reading(chron):
    _put(chron, "d", "2026-12-01T00:00:00Z", "x")
    with pytest.raises(ValueError, match="not a date"):
        _mem(chron).recall_insights(start_date="last tuesday")


def test_local_zone_setting_moves_bare_date_bounds(chron, monkeypatch):
    from sovereign_stack import instants

    _put(chron, "d", "2026-12-01T03:00:00+00:00", "late-utc")
    monkeypatch.setenv("SOVEREIGN_LOCAL_TZ", "UTC")
    instants.local_tz.cache_clear()
    try:
        got = _contents(_mem(chron).recall_insights(start_date="2026-11-30", end_date="2026-11-30"))
        assert got == []
        got = _contents(_mem(chron).recall_insights(start_date="2026-12-01"))
        assert got == ["late-utc"]
    finally:
        instants.local_tz.cache_clear()


def test_unknown_local_zone_falls_back_and_logs_once(chron, monkeypatch, caplog):
    from sovereign_stack import instants

    _put(chron, "d", "2026-12-01T03:00:00+00:00", "late-utc")
    monkeypatch.setenv("SOVEREIGN_LOCAL_TZ", "Not/AZone")
    instants.local_tz.cache_clear()
    try:
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.instants"):
            for _ in range(3):
                got = _contents(
                    _mem(chron).recall_insights(start_date="2026-11-30", end_date="2026-11-30")
                )
                assert got == ["late-utc"]
        warnings = [r for r in caplog.records if "Not/AZone" in r.getMessage()]
        assert len(warnings) == 1
    finally:
        instants.local_tz.cache_clear()


# ── the clock changes ──────────────────────────────────────────────────────


def test_fall_back_order_and_bare_date(chron):
    # 2026-11-01: 01:00-02:00 New York happens twice.
    _put(chron, "d", "2026-11-01T01:30:00-04:00", "first-0130")  # 05:30Z
    _put(chron, "d", "2026-11-01T01:15:00-05:00", "second-0115")  # 06:15Z
    _put(chron, "d", "2026-11-01T06:00:00+00:00", "utc-0600")  # 06:00Z
    _put(chron, "d", "2026-11-02T04:30:00+00:00", "late-1101")  # 23:30 EST on 11-01
    _put(chron, "d", "2026-11-01T03:59:00+00:00", "late-1031")  # 23:59 EDT on 10-31
    mem = _mem(chron)
    assert _contents(mem.recall_insights(order="oldest", limit=50)) == [
        "late-1031",
        "first-0130",
        "utc-0600",
        "second-0115",
        "late-1101",
    ]
    got = _contents(
        mem.recall_insights(start_date="2026-11-01", end_date="2026-11-01", order="oldest")
    )
    assert got == ["first-0130", "utc-0600", "second-0115", "late-1101"]


def test_spring_forward_order_and_bare_date(chron):
    _put(chron, "d", "2026-03-08T01:59:00-05:00", "before")  # 06:59Z
    _put(chron, "d", "2026-03-08T03:01:00-04:00", "after")  # 07:01Z
    _put(chron, "d", "2026-03-08T07:00:00Z", "between")  # 07:00Z
    _put(chron, "d", "2026-03-09T03:30:00+00:00", "late-0308")  # 23:30 EDT on 03-08
    _put(chron, "d", "2026-03-08T04:30:00+00:00", "late-0307")  # 23:30 EST on 03-07
    mem = _mem(chron)
    assert _contents(mem.recall_insights(order="oldest", limit=50)) == [
        "late-0307",
        "before",
        "between",
        "after",
        "late-0308",
    ]
    got = _contents(
        mem.recall_insights(start_date="2026-03-08", end_date="2026-03-08", order="oldest")
    )
    assert got == ["before", "between", "after", "late-0308"]


# ── zone-less and unreadable stamps ────────────────────────────────────────


def test_zone_less_winter_stamp_reads_as_new_york(chron):
    # 20:00 zone-less in winter = 01:00Z next day, after 00:30Z.
    _put(chron, "d", "2026-11-30T20:00:00", "naive-winter")
    _put(chron, "d", "2026-12-01T00:30:00Z", "utc")
    _put(chron, "d", "2026-12-01T01:30:00Z", "utc-later")
    got = _contents(_mem(chron).recall_insights(order="oldest", limit=50))
    assert got == ["utc", "naive-winter", "utc-later"]


def test_zone_less_summer_stamp_reads_as_new_york(chron):
    # 23:00 zone-less in summer = 03:00Z next day (-04:00), after 02:00Z.
    _put(chron, "d", "2026-07-01T23:00:00", "naive-summer")
    _put(chron, "d", "2026-07-02T02:00:00Z", "utc")
    _put(chron, "d", "2026-07-02T03:30:00Z", "utc-later")
    got = _contents(_mem(chron).recall_insights(order="oldest", limit=50))
    assert got == ["utc", "naive-summer", "utc-later"]


def test_unreadable_stamps_do_not_break_a_read_and_sit_at_the_oldest_end(chron):
    _put(chron, "d", "2026-12-01T00:00:00Z", "good")
    _put(chron, "d", "not a time", "garbage")
    _put(chron, "d", None, "null")
    _put(chron, "d", 12345, "number")
    _put(chron, "d", "2026-11-30T19:00:00-05:00", "good-offset")
    mem = _mem(chron)
    oldest = _contents(mem.recall_insights(order="oldest", limit=50))
    assert oldest[-2:] == ["good", "good-offset"] or oldest[-2:] == ["good-offset", "good"]
    assert set(oldest[:3]) == {"garbage", "null", "number"}
    newest = _contents(mem.recall_insights(order="newest", limit=50))
    assert newest == list(reversed(oldest))
    # A start bound leaves unreadable stamps out; an end bound keeps them.
    assert set(_contents(mem.recall_insights(start_date="2026-01-01", limit=50))) == {
        "good",
        "good-offset",
    }
    assert set(_contents(mem.recall_insights(end_date="2026-12-31", limit=50))) == {
        "good",
        "good-offset",
        "garbage",
        "null",
        "number",
    }


# ── the envelope under the new order ───────────────────────────────────────


def test_envelope_and_offset_paging_are_stable(chron):
    _mixed(chron)
    mem = _mem(chron)
    pages = []
    offset = 0
    while True:
        env = mem.recall_insights(order="oldest", limit=2, offset=offset, envelope=True)
        assert env["total_matched"] == len(MIXED)
        pages.extend(_contents(env["items"]))
        if not env["truncated"]:
            assert env["continuation"] is None
            break
        assert env["continuation"] == {"offset": offset + 2, "limit": 2}
        assert env["partial_reasons"] == [f"truncated:{len(MIXED)}"]
        offset = env["continuation"]["offset"]
    assert pages == TRUE_ORDER


# ── since_last_reflection ──────────────────────────────────────────────────


def test_last_reflection_is_the_latest_moment_not_the_latest_text(chron):
    _put(chron, "reflection", "2026-12-01T00:30:00Z", "r-utc")  # 00:30Z
    _put(chron, "reflection", "2026-11-30T20:00:00-05:00", "r-offset")  # 01:00Z
    mem = _mem(chron)
    assert mem.last_reflection_timestamp() == "2026-11-30T20:00:00-05:00"
    _put(chron, "d", "2026-12-01T00:45:00Z", "between")
    _put(chron, "d", "2026-12-01T01:30:00Z", "after")
    got = _contents(mem.recall_insights(since_last_reflection=True, order="oldest", limit=50))
    assert got == ["r-offset", "after"]


# ── the lived layer ────────────────────────────────────────────────────────


def test_lived_read_and_index_come_back_in_time_order(tmp_path):
    import _phase4_fixture as fx

    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    chron = root / "chronicle"
    for stamp, name in MIXED:
        _put(chron, "lived,made-up-orchard", stamp, f"lived {name}", layer="ground_truth")

    full = json.loads(
        fx.run_door(root, "recall_insights", {"lived": True, "order": "oldest", "limit": 50})
    )
    assert [i["content"] for i in full["items"]] == [f"lived {n}" for n in TRUE_ORDER]

    index = json.loads(
        fx.run_door(
            root,
            "recall_insights",
            {"lived": True, "index": True, "order": "newest", "limit": 50},
        )
    )
    assert [r["first_words"] for r in index["items"]] == [
        f"lived {n}" for n in reversed(TRUE_ORDER)
    ]


# ── the one function, directly ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-12-01T00:00:00Z", datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)),
        ("2026-12-01T00:00:00z", datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)),
        ("2026-12-01T00:00:00+00:00", datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)),
        ("2026-11-30T19:41:17-05:00", datetime(2026, 12, 1, 0, 41, 17, tzinfo=timezone.utc)),
        ("2026-07-01T21:00:00-0400", datetime(2026, 7, 2, 1, 0, tzinfo=timezone.utc)),
        (
            "2026-12-01T00:00:00.1234567+00:00",
            datetime(2026, 12, 1, 0, 0, 0, 123456, tzinfo=timezone.utc),
        ),
        ("2026-12-01T00:00:00.5Z", datetime(2026, 12, 1, 0, 0, 0, 500000, tzinfo=timezone.utc)),
        ("2026-12-01 00:00:00+00:00", datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)),
        # Zone-less: New York wall clock.
        ("2026-11-30T20:00:00", datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)),
        ("2026-07-01T23:00:00", datetime(2026, 7, 2, 3, 0, tzinfo=timezone.utc)),
        ("2026-11-30", datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)),
        # Fall back: the repeated hour reads as its first occurrence (EDT).
        ("2026-11-01T01:30:00", datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)),
        # Spring forward: a time in the gap reads with the earlier offset (EST).
        ("2026-03-08T02:30:00", datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)),
    ],
)
def test_parse_stamp_reads_every_spelling(raw, expected):
    from sovereign_stack.instants import parse_stamp

    got = parse_stamp(raw)
    assert got == expected
    assert got.utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "garbage",
        12345,
        1.5,
        {},
        [],
        "2026-13-01",
        "2026-02-30T00:00:00Z",
        "2026-12-01T25:00:00Z",
        "2026-12-01T00:00:00+25:00",
        "0001-01-01T00:00:00+05:00",
    ],
)
def test_unreadable_stamps_never_raise(raw):
    from sovereign_stack.instants import UNREADABLE_INSTANT, parse_stamp, stamp_instant, stamp_key

    assert parse_stamp(raw) is None
    assert stamp_instant(raw) == UNREADABLE_INSTANT
    key = stamp_key(raw)
    assert key[0] == UNREADABLE_INSTANT
    assert isinstance(key[1], str)


def test_bound_instant_reads_bare_and_zoned_bounds():
    from sovereign_stack.instants import bound_instant

    utc = timezone.utc
    assert bound_instant("2026-11-30", end=False) == datetime(2026, 11, 30, 5, tzinfo=utc)
    assert bound_instant("2026-11-30", end=True) == datetime(2026, 12, 1, 5, tzinfo=utc)
    # The fall-back day is 25 hours long; the spring-forward day 23.
    assert (
        bound_instant("2026-11-01", end=True) - bound_instant("2026-11-01", end=False)
    ).total_seconds() == 25 * 3600
    assert (
        bound_instant("2026-03-08", end=True) - bound_instant("2026-03-08", end=False)
    ).total_seconds() == 23 * 3600
    assert bound_instant("2026-12", end=True) == datetime(2027, 1, 1, 5, tzinfo=utc)
    assert bound_instant("2026-12-01T00:00:00Z", end=False) == datetime(2026, 12, 1, tzinfo=utc)
    assert bound_instant("2026-12-01T00:00:00Z", end=True) == datetime(
        2026, 12, 1, 0, 0, 1, tzinfo=utc
    )
    assert bound_instant("2026-12-01T00:00:00.000000Z", end=True) == datetime(
        2026, 12, 1, 0, 0, 0, 1, tzinfo=utc
    )
    with pytest.raises(ValueError):
        bound_instant("yesterday", end=False)
