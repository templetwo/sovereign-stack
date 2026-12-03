"""
The record stamps the owner's local time (Local Time Law, part 3; 2026-12-02).

Every test here uses made-up owner settings (an owner.json under a temporary
SOVEREIGN_ROOT), temporary roots, made-up entries and frozen clocks. Writer
tests run in TWO made-up zones, America/New_York and Asia/Kolkata (+05:30), so
a fixed offset or a whole-hour assumption fails. Frozen moments carry a
nonzero microsecond so the stamp's full shape is checked.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from sovereign_stack import instants
from sovereign_stack import stack_time as st

ZONES = ("America/New_York", "Asia/Kolkata")
# 2026-12-02 19:30:55.469905 in New York (EST, -05:00) = 00:30:55 UTC on 12-03.
WINTER = datetime(2026, 12, 3, 0, 30, 55, 469905, tzinfo=timezone.utc)
# 2026-07-04 12:00:00.250000 UTC: New York is on daylight time (-04:00).
SUMMER = datetime(2026, 7, 4, 12, 0, 0, 250000, tzinfo=timezone.utc)
STAMP_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}[+-]\d{2}:\d{2}$")


def _set_owner_zone(monkeypatch, root, zone):
    """Made-up owner settings: owner.json under a temporary root names
    ``zone``; no environment override. ``zone=None`` writes no owner.json."""
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    if zone is not None:
        (root / "owner.json").write_text(json.dumps({"name": "Made-up Owner", "timezone": zone}))
    instants.local_tz.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_zone_cache():
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


@pytest.fixture(params=ZONES)
def zone(request, monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "owner-root", request.param)
    return request.param


def _expected(moment: datetime, zone_name: str) -> str:
    return moment.astimezone(ZoneInfo(zone_name)).isoformat()


# ── T2: the one stamp maker ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "moment, zone_name, want",
    [
        (WINTER, "America/New_York", "2026-12-02T19:30:55.469905-05:00"),
        (SUMMER, "America/New_York", "2026-07-04T08:00:00.250000-04:00"),
        (WINTER, "Asia/Kolkata", "2026-12-03T06:00:55.469905+05:30"),
        (SUMMER, "Asia/Kolkata", "2026-07-04T17:30:00.250000+05:30"),
    ],
)
def test_record_stamp_is_the_owner_zone_with_its_offset(
    monkeypatch, tmp_path, moment, zone_name, want
):
    _set_owner_zone(monkeypatch, tmp_path / "r", zone_name)
    got = st.record_stamp(moment)
    assert got == want
    assert STAMP_SHAPE.match(got)
    assert instants.parse_stamp(got) == moment


def test_record_stamp_and_the_door_resolve_the_same_zone(zone):
    stamp = st.record_stamp(WINTER)
    door = st.stack_time(WINTER)
    assert door["zone"] == zone
    # Same zone, same offset, same wall clock to the second.
    assert stamp[:19] == door["local_iso"][:19]
    assert stamp[-6:] == door["local_iso"][-6:]


def test_record_stamp_reads_the_clock_through_read_clock(zone, monkeypatch):
    monkeypatch.setattr(st, "read_clock", lambda: WINTER)
    assert st.record_stamp() == _expected(WINTER, zone)


def test_record_stamp_takes_a_naive_moment_as_utc(zone):
    assert st.record_stamp(WINTER.replace(tzinfo=None)) == _expected(WINTER, zone)


def test_with_no_owner_settings_the_default_zone_is_used_and_named(monkeypatch, tmp_path):
    """Test (6): no SOVEREIGN_LOCAL_TZ, no owner.json -> America/New_York, and
    the door names the zone it used."""
    _set_owner_zone(monkeypatch, tmp_path / "bare", None)
    assert st.stack_time(WINTER)["zone"] == instants.DEFAULT_LOCAL_TZ_NAME == "America/New_York"
    assert st.record_stamp(WINTER) == "2026-12-02T19:30:55.469905-05:00"


def test_the_environment_setting_wins_over_owner_json(monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "r", "America/New_York")
    monkeypatch.setenv(instants.LOCAL_TZ_ENV, "Asia/Kolkata")
    instants.local_tz.cache_clear()
    assert st.record_stamp(WINTER).endswith("+05:30")


def test_a_write_never_fails_for_want_of_a_zone(monkeypatch):
    def broken():
        raise OSError("simulated: no time zone data on this host")

    monkeypatch.setattr(st, "local_tz", broken)
    assert st.record_stamp(WINTER) == "2026-12-03T00:30:55.469905+00:00"


def test_a_whole_second_drops_the_fraction_exactly_as_isoformat_always_did(zone):
    whole = WINTER.replace(microsecond=0)
    assert st.record_stamp(whole) == whole.astimezone(ZoneInfo(zone)).isoformat()
    assert "." not in st.record_stamp(whole)
