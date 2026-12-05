"""On Python 3.10 the readers read the stamp forms 3.11 and later read.

WHY (2026-12-05). Python 3.10's datetime.fromisoformat refuses a trailing "Z",
a fraction that is not 3 or 6 digits, and an offset written "+0000"; 3.11 and
later read all of them. Several readers swallowed that refusal, so on 3.10 the
house quietly showed a raw stamp instead of the local time, ranked by a wrong
age, or left an entry out. provenance.read_iso answers on 3.10 what 3.11 and
later answer, and those readers now go through it.

Each test below feeds a reader every one of those forms and checks the moment,
the age, or the shown local time. Run on Python 3.10 against the code before
this change, each of them fails; on 3.11 and 3.12 they pass either way, because
there the builtin already read the forms. Made-up stamps and made-up entries
only.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from sovereign_stack import instants

# One moment, in every spelling Python 3.10's builtin refuses, with the
# microseconds each spelling carries.
BASE = "2026-12-03T00:30:55"
MOMENT = datetime(2026, 12, 3, 0, 30, 55, tzinfo=timezone.utc)
REFUSED_ON_310 = {
    BASE + "Z": 0,
    BASE + ".5+00:00": 500000,
    BASE + ".1234567+00:00": 123456,
    BASE + "+0000": 0,
}


def _spell(moment: datetime) -> dict[str, datetime]:
    """``moment`` (aware, whole seconds) in each refused spelling, mapped to
    the moment that spelling names."""
    base = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return {
        base + "Z": moment,
        base + ".5+00:00": moment + timedelta(microseconds=500000),
        base + ".1234567+00:00": moment + timedelta(microseconds=123456),
        base + "+0000": moment,
    }


@pytest.fixture(autouse=True)
def _fresh_zone_cache(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


# ── memory._parse_iso (and reflexive, which reads through it) ──────────────


def test_parse_iso_reads_the_moment():
    from sovereign_stack.memory import _parse_iso

    for stamp, micro in REFUSED_ON_310.items():
        parsed = _parse_iso(stamp)
        assert parsed is not None, f"{stamp!r} read as unreadable"
        assert parsed == MOMENT + timedelta(microseconds=micro), stamp


def test_parse_iso_keeps_the_stamps_own_wall_clock_and_leaves_no_zone_naive():
    """What it returns is the shape it always returned: the stamp's own wall
    clock and offset (the thread-id backfill takes its strftime), and a naive
    datetime for a stamp with no zone (dedup and seasons rely on that)."""
    from sovereign_stack.memory import _parse_iso

    offset = _parse_iso("2026-12-02T19:30:55.5-0500")
    assert offset is not None
    assert (offset.hour, offset.utcoffset()) == (19, timedelta(hours=-5))
    naive = _parse_iso("2026-12-02T19:30:55.5")
    assert naive == datetime(2026, 12, 2, 19, 30, 55, 500000)
    assert naive.tzinfo is None
    # Still refused, as on 3.11 and 3.12.
    assert _parse_iso("2026-12-02T19:30:55z") is None
    assert _parse_iso("2026") is None
    assert _parse_iso(None) is None


@pytest.mark.parametrize(
    ("zone", "want"), [("America/New_York", "19:30"), ("Asia/Kolkata", "06:00")]
)
def test_reflexive_shows_the_local_time_not_the_raw_stamp(monkeypatch, zone, want):
    from sovereign_stack.reflexive import PerTurnPriors

    monkeypatch.setenv(instants.LOCAL_TZ_ENV, zone)
    instants.local_tz.cache_clear()
    for stamp in REFUSED_ON_310:
        assert PerTurnPriors._short_time(stamp) == f"{want} {zone}", stamp


def test_reflexive_honk_window_reads_every_spelling(tmp_path):
    from sovereign_stack.reflexive import PerTurnPriors, ReflexiveSurface

    root = tmp_path / ".sovereign"
    root.mkdir()
    recent = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=5)
    for stamp in _spell(recent):
        honk = {"level": "low", "pattern": "made-up-pattern", "timestamp": stamp}
        pft = PerTurnPriors(ReflexiveSurface(root), root, honks_fn=lambda h=honk: [h])
        assert pft._recent_drift_honk() == honk, f"{stamp!r} left out of the honk window"


# ── witness.days_old (the recency score of reflexive and triage) ───────────


def test_days_old_reads_every_spelling():
    from sovereign_stack.witness import days_old

    three_days = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3, hours=1)
    for stamp in _spell(three_days):
        assert days_old(stamp) == 3, f"{stamp!r} read as {days_old(stamp)} days old"


# ── metabolism context_retrieve (its recency bonus) ────────────────────────


def test_context_retrieve_gives_a_recent_entry_its_recency(monkeypatch):
    from sovereign_stack import metabolism

    recent = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    older = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    insights = [
        {
            "content": "made-up older entry",
            "_domain_dir": "made-up",
            "timestamp": older,
            "layer": "hypothesis",
        }
    ] + [
        {
            "content": f"made-up recent entry {i}",
            "_domain_dir": "made-up",
            "timestamp": stamp,
            "layer": "hypothesis",
        }
        for i, stamp in enumerate(_spell(recent))
    ]
    monkeypatch.setattr(metabolism, "_load_all_insights", lambda: insights)
    text = asyncio.run(
        metabolism.handle_metabolism_tool(
            "context_retrieve", {"current_focus": "nothing-matches-this", "limit": 10}
        )
    )[0].text
    older_at = text.find("made-up older entry")
    assert older_at != -1
    for i in range(len(insights) - 1):
        at = text.find(f"made-up recent entry {i}")
        assert at != -1, f"recent entry {i} lost its recency and dropped out"
        assert at < older_at, f"recent entry {i} ranked below a five-day-old one"


# ── synthesis daemon's window and comms' message time ──────────────────────


def test_synthesis_window_reads_every_spelling():
    from sovereign_stack.daemons.synthesis_daemon import _iso_to_dt

    for stamp, want in _spell(MOMENT).items():
        assert _iso_to_dt(stamp) == want, f"{stamp!r} left out of the window"


def test_comms_message_time_reads_every_spelling():
    from sovereign_stack import comms

    for stamp, want in _spell(MOMENT).items():
        assert comms._parse_timestamp(stamp) == want.timestamp(), stamp


# ── the shared reading itself ───────────────────────────────────────────────


def test_read_iso_answers_what_the_builtin_answers_on_311_and_later():
    """The contract the readers above rely on: the builtin's shape (own
    offset, naive without a zone), and the builtin's refusals of forms 3.11
    and 3.12 refuse too."""
    from sovereign_stack.provenance import read_iso

    for stamp, micro in REFUSED_ON_310.items():
        assert read_iso(stamp) == MOMENT + timedelta(microseconds=micro), stamp
    assert read_iso("2026-12-02T19:30:55.5").tzinfo is None
    assert read_iso("2026-12-02T19:30:55.5-05:00").utcoffset() == timedelta(hours=-5)
    for refused in ("2026-12-02T19:30:55z", "2026", "2026-12", " 2026-12-02", "x", ""):
        with pytest.raises(ValueError):
            read_iso(refused)
    with pytest.raises(ValueError):
        read_iso("2026-12-02T19:30:55.5 +00:00")
    with pytest.raises(TypeError):
        read_iso(5)


# A space before an uppercase "Z" after a short or comma fraction. Python 3.11's
# and 3.12's builtin refuse these two forms, so read_iso refuses them on every
# interpreter, and an age built on them stays the "unreadable" 0 it always was.
SPACE_Z_REFUSED = ("2026-03-01T12:00:00.5 Z", "2026-03-01T12:00:00,5 Z")


def test_read_iso_refuses_a_space_before_Z_after_a_short_fraction():
    from sovereign_stack.provenance import read_iso
    from sovereign_stack.witness import days_old

    for stamp in SPACE_Z_REFUSED:
        with pytest.raises(ValueError):
            read_iso(stamp)
        assert days_old(stamp) == 0, f"{stamp!r} was read"
