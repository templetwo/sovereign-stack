"""
T5: a time the CALLER gives (Local Time Law, part 3; 2026-12-02). Report only:
these tests pin what the code does, and this build changes none of it.

original_timestamp (record_insight, record_learning, record_open_thread):
  * stored EXACTLY as the caller gave it, in `timestamp`; the write moment goes
    to `occurred_at`, which since T3 is the owner's local time with its offset.
  * with an offset or Z: that moment, for every reader.
  * with NO zone: the validator's bounds check reads it as UTC (memory.
    _validate_original_timestamp), while every reader reads a stored zone-less
    stamp as New York wall clock (instants.NAIVE_STAMP_TZ). Left as it is
    (the 2026-12-01 build's open choice); pinned below so a change is seen.
start_date / end_date (recall_insights): with a zone, that moment; without,
  the owner's local time (instants.bound_instant), a whole unit for an end.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sovereign_stack import instants
from sovereign_stack.memory import ExperientialMemory
from tests.test_localtime_record import _Clock
from tests.test_localtime_stamps import _set_owner_zone

NOW = datetime(2026, 12, 2, 17, 0, 0, 500000, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _fresh_zone_cache():
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


@pytest.fixture()
def mem(monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "o", "Asia/Kolkata")
    _Clock(monkeypatch, NOW)
    return ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))


@pytest.mark.parametrize(
    "given, moment_utc",
    [
        ("2026-11-30T19:41:17-05:00", "2026-12-01T00:41:17+00:00"),
        ("2026-12-01T00:41:17Z", "2026-12-01T00:41:17+00:00"),
        # Zone-less: readers take New York wall clock.
        ("2026-11-30T19:41:17", "2026-12-01T00:41:17+00:00"),
        ("2026-06-19", "2026-06-19T04:00:00+00:00"),
    ],
)
def test_original_timestamp_is_stored_as_given_and_read_as_its_moment(mem, given, moment_utc):
    path = mem.record_insight(
        domain="made-up", content=f"given {given}", session_id="s", original_timestamp=given
    )
    row = json.loads(Path(path).read_text().splitlines()[-1])
    assert row["timestamp"] == given
    assert row["occurred_at"] == "2026-12-02T22:30:00.500000+05:30"
    assert instants.parse_stamp(given) == datetime.fromisoformat(moment_utc)


def test_a_zone_less_original_timestamp_is_bounds_checked_as_utc_but_read_as_new_york(mem):
    """16:59 with no zone, written when it is 17:00 UTC: the validator reads it
    as UTC (one minute ago) and accepts it; every reader places it at 21:59
    UTC, almost five hours AFTER it was written. Reported, unchanged."""
    given = "2026-12-02T16:59:00"
    path = mem.record_insight(
        domain="made-up", content="zone-less", session_id="s", original_timestamp=given
    )
    assert json.loads(Path(path).read_text().splitlines()[-1])["timestamp"] == given
    assert instants.parse_stamp(given) == datetime(2026, 12, 2, 21, 59, tzinfo=timezone.utc)
    assert instants.parse_stamp(given) > NOW


@pytest.mark.parametrize(
    "start, end, want",
    [
        # Without a zone: the owner's (Kolkata) local day.
        ("2026-12-01", "2026-12-01", ["kolkata-day"]),
        # With a zone: exactly that span.
        ("2026-12-01T00:00:00Z", "2026-12-01T23:59:59Z", ["utc-day"]),
    ],
)
def test_date_bounds_with_and_without_a_zone(mem, start, end, want):
    rows = {
        "kolkata-day": "2026-11-30T19:00:00+00:00",  # 00:30 on 12-01 in Kolkata
        "utc-day": "2026-12-01T19:00:00+00:00",  # 00:30 on 12-02 in Kolkata
    }
    for label, stamp in rows.items():
        shard = mem.insights_dir / "made-up" / f"{label}.jsonl"
        shard.parent.mkdir(parents=True, exist_ok=True)
        shard.write_text(
            json.dumps({"timestamp": stamp, "domain": "made-up", "content": label}) + "\n"
        )
    got = mem.recall_insights(limit=10, order="oldest", start_date=start, end_date=end)
    assert [r["content"] for r in got] == want
