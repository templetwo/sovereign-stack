"""Sovereign Stack time: the clock function and the one line (Local Time Law,
part 6, 2026-12-01: "the door gives the time").

Every expected value below was worked out independently of the code under test
(the zone's offset on each date, the weekday of each date); every moment is
injected, so nothing here depends on the real clock or the machine's zone.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from sovereign_stack import instants
from sovereign_stack import stack_time as st

INSTRUCTION = (
    "This is the present time in the owner's local time. Take your time from this "
    "line and from the Stack after it, from no other clock or zone; if you cannot "
    "read it, say so and do not guess."
)


def _utc(*parts) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _owner_zone_default(monkeypatch):
    """The owner's setting at its default, read fresh for each test."""
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


# (UTC moment, local ISO, plain form)
CASES = [
    pytest.param(
        _utc(2026, 12, 1, 16, 35, 2),
        "2026-12-01T11:35:02-05:00",
        "Tuesday, December 1, 2026, 11:35:02 AM EST",
        id="winter-EST",
    ),
    pytest.param(
        _utc(2026, 7, 4, 16, 0, 0),
        "2026-07-04T12:00:00-04:00",
        "Saturday, July 4, 2026, 12:00:00 PM EDT",
        id="summer-EDT-noon",
    ),
    pytest.param(
        _utc(2026, 3, 8, 6, 59, 59),
        "2026-03-08T01:59:59-05:00",
        "Sunday, March 8, 2026, 1:59:59 AM EST",
        id="spring-forward-before",
    ),
    pytest.param(
        _utc(2026, 3, 8, 7, 0, 0),
        "2026-03-08T03:00:00-04:00",
        "Sunday, March 8, 2026, 3:00:00 AM EDT",
        id="spring-forward-after",
    ),
    pytest.param(
        _utc(2026, 11, 1, 5, 59, 59),
        "2026-11-01T01:59:59-04:00",
        "Sunday, November 1, 2026, 1:59:59 AM EDT",
        id="fall-back-before",
    ),
    pytest.param(
        _utc(2026, 11, 1, 6, 0, 0),
        "2026-11-01T01:00:00-05:00",
        "Sunday, November 1, 2026, 1:00:00 AM EST",
        id="fall-back-after",
    ),
    pytest.param(
        _utc(2026, 12, 2, 3, 0, 0),
        "2026-12-01T22:00:00-05:00",
        "Tuesday, December 1, 2026, 10:00:00 PM EST",
        id="evening-local-date-differs-from-utc-date",
    ),
    pytest.param(
        _utc(2026, 12, 1, 5, 7, 9),
        "2026-12-01T00:07:09-05:00",
        "Tuesday, December 1, 2026, 12:07:09 AM EST",
        id="just-after-midnight-is-12-am",
    ),
]


class TestTheClockFunction:
    @pytest.mark.parametrize("moment,local_iso,plain", CASES)
    def test_local_forms(self, moment, local_iso, plain):
        t = st.stack_time(moment)
        assert t["local_iso"] == local_iso
        assert t["plain"] == plain
        assert t["zone"] == "America/New_York"
        assert t["utc_iso"] == moment.isoformat().replace("+00:00", "Z")
        assert set(t) == {"local_iso", "plain", "zone", "utc_iso"}

    @pytest.mark.parametrize("moment,local_iso,plain", CASES)
    def test_plain_and_iso_and_utc_name_the_same_moment(self, moment, local_iso, plain):
        t = st.stack_time(moment)
        from_iso = datetime.fromisoformat(t["local_iso"])
        from_utc = datetime.fromisoformat(t["utc_iso"].replace("Z", "+00:00"))
        assert from_iso == from_utc == moment
        # The plain form, read back without its weekday and zone word, is the
        # ISO form's wall clock; its weekday is that date's weekday.
        weekday, rest = t["plain"].split(", ", 1)
        wall = datetime.strptime(rest.rsplit(" ", 1)[0], "%B %d, %Y, %I:%M:%S %p")
        assert wall == from_iso.replace(tzinfo=None)
        assert weekday == from_iso.strftime("%A")
        from zoneinfo import ZoneInfo

        assert t["plain"].rsplit(" ", 1)[1] == from_iso.astimezone(ZoneInfo(t["zone"])).tzname()

    def test_winter_is_est_minus_five_and_summer_is_edt_minus_four(self):
        winter = st.stack_time(_utc(2026, 1, 15, 12, 0, 0))
        summer = st.stack_time(_utc(2026, 8, 15, 12, 0, 0))
        assert winter["local_iso"].endswith("-05:00") and winter["plain"].endswith(" EST")
        assert summer["local_iso"].endswith("-04:00") and summer["plain"].endswith(" EDT")

    def test_cut_to_the_whole_second(self):
        t = st.stack_time(datetime(2026, 12, 1, 16, 35, 2, 999999, tzinfo=timezone.utc))
        assert t["local_iso"] == "2026-12-01T11:35:02-05:00"
        assert t["utc_iso"] == "2026-12-01T16:35:02Z"

    def test_an_aware_moment_in_another_offset_is_the_same_instant(self):
        from datetime import timedelta

        other = datetime(2026, 12, 1, 17, 35, 2, tzinfo=timezone(timedelta(hours=1)))
        assert st.stack_time(other)["local_iso"] == "2026-12-01T11:35:02-05:00"

    def test_a_naive_moment_is_read_as_utc(self):
        assert (
            st.stack_time(datetime(2026, 12, 1, 16, 35, 2))["local_iso"]
            == "2026-12-01T11:35:02-05:00"
        )

    def test_no_moment_reads_the_clock_once(self, monkeypatch):
        reads = []

        def clock():
            reads.append(1)
            return _utc(2026, 12, 1, 16, 35, 2)

        monkeypatch.setattr(st, "read_clock", clock)
        t = st.stack_time()
        assert reads == [1]
        assert t["local_iso"] == "2026-12-01T11:35:02-05:00"

    def test_the_real_clock_answers_with_an_aware_moment(self):
        now = st.read_clock()
        assert now.tzinfo is not None and now.utcoffset().total_seconds() == 0

    def test_an_unknown_zone_name_falls_back_and_still_returns(self, monkeypatch):
        monkeypatch.setenv(instants.LOCAL_TZ_ENV, "Not/A_Real_Zone")
        instants.local_tz.cache_clear()
        t = st.stack_time(_utc(2026, 12, 1, 16, 35, 2))
        assert t["zone"] == "America/New_York"
        assert t["local_iso"] == "2026-12-01T11:35:02-05:00"

    def test_the_owner_setting_moves_the_zone(self, monkeypatch):
        monkeypatch.setenv(instants.LOCAL_TZ_ENV, "Europe/London")
        instants.local_tz.cache_clear()
        t = st.stack_time(_utc(2026, 7, 4, 16, 0, 0))
        assert t["zone"] == "Europe/London"
        assert t["plain"] == "Saturday, July 4, 2026, 5:00:00 PM BST"

    def test_never_raises_when_no_zone_can_be_loaded(self, monkeypatch):
        def broken():
            raise OSError("simulated: no time zone data on this host")

        monkeypatch.setattr(st, "local_tz", broken)
        t = st.stack_time(_utc(2026, 12, 1, 16, 35, 2))
        assert t["local_iso"] is None and t["plain"] is None
        assert t["utc_iso"] == "2026-12-01T16:35:02Z"
        assert "could not be loaded" in t["unavailable"]

    def test_never_raises_on_a_bad_moment_or_a_failed_clock(self, monkeypatch):
        assert st.stack_time("not a moment")["local_iso"] is None  # type: ignore[arg-type]

        def dead():
            raise RuntimeError("simulated clock failure")

        monkeypatch.setattr(st, "read_clock", dead)
        t = st.stack_time()
        assert t["local_iso"] is None and "clock could not be read" in t["unavailable"]

    def test_it_reads_nothing_from_the_store(self, monkeypatch, tmp_path):
        """It must not touch the filesystem: open() is made to fail."""
        import builtins

        def no_open(*a, **k):
            raise AssertionError("stack_time opened a file")

        t_before = st.stack_time(_utc(2026, 12, 1, 16, 35, 2))  # warm the zone cache
        monkeypatch.setattr(builtins, "open", no_open)
        assert st.stack_time(_utc(2026, 12, 1, 16, 35, 2)) == t_before


class TestTheLine:
    def test_the_exact_line(self):
        line = st.stack_time_line(st.stack_time(_utc(2026, 12, 1, 16, 35, 2)))
        assert line == (
            "SOVEREIGN STACK TIME: Tuesday, December 1, 2026, 11:35:02 AM EST "
            "(2026-12-01T11:35:02-05:00, America/New_York). " + INSTRUCTION
        )

    def test_the_stored_stamps_clause(self):
        line = st.stack_time_line(st.stack_time(_utc(2026, 12, 1, 16, 35, 2)), stored_stamps=True)
        assert line.endswith(
            INSTRUCTION + " Times of stored entries on this page are shown in the same zone "
            "(America/New_York); each entry keeps the stamp it was written with."
        )

    def test_one_line(self):
        line = st.stack_time_line(st.stack_time(_utc(2026, 12, 1, 16, 35, 2)), stored_stamps=True)
        assert "\n" not in line

    def test_unavailable_says_so_and_does_not_guess(self, monkeypatch):
        monkeypatch.setattr(st, "local_tz", lambda: (_ for _ in ()).throw(OSError("no tzdata")))
        line = st.stack_time_line(st.stack_time(_utc(2026, 12, 1, 16, 35, 2)))
        assert line.startswith("SOVEREIGN STACK TIME: unavailable on this call (")
        assert "Do not guess the date or the time; say that you cannot read it." in line
        assert "2026" not in line.split("(", 1)[0]

    def test_local_iso_of(self):
        assert st.local_iso_of(_utc(2026, 12, 2, 3, 0, 0)) == "2026-12-01T22:00:00-05:00"
        assert st.local_iso_of(None) is None
