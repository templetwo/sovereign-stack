"""
T4: what is shown (Local Time Law, part 3; 2026-12-02).

The doors and the live tools show times in the owner's local time and say the
zone. A stamp already in the record is shown converted, for display only; its
stored bytes and any stamp quoted inside an entry's content are untouched. No
door or tool answer prints UTC as the present time.

Made-up owner settings (an owner.json under the fixture's root), the made-up
phase-4 fixture, a held clock, two zones.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from sovereign_stack import instants
from sovereign_stack import stack_time as st
from tests import _phase4_fixture as fx

ZONES = ("America/New_York", "Asia/Kolkata")
HELD = datetime(2026, 12, 1, 16, 35, 2, 123456, tzinfo=timezone.utc)
# The held moment as each zone's wall clock, and as UTC.
LOCAL_NOW = {
    "America/New_York": "2026-12-01T11:35:02-05:00",
    "Asia/Kolkata": "2026-12-01T22:05:02+05:30",
}
UTC_NOW_TEXTS = ("2026-12-01T16:35:02", "16:35:02", "4:35:02 PM")


@pytest.fixture(autouse=True)
def _fresh_zone_cache(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


# ── the display helper ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw, zone, want",
    [
        ("2026-12-03T00:30:55.469905+00:00", "America/New_York", "2026-12-02T19:30:55-05:00"),
        ("2026-12-03T00:30:55Z", "Asia/Kolkata", "2026-12-03T06:00:55+05:30"),
        # Zone-less: read by the stored-stamp rule (New York), shown in the owner's zone.
        ("2026-12-02T23:59:30", "Asia/Kolkata", "2026-12-03T10:29:30+05:30"),
        ("2026-12-02T19:30:55.1-05:00", "America/New_York", "2026-12-02T19:30:55-05:00"),
    ],
)
def test_shown_stamp_is_the_same_moment_in_the_owner_zone(monkeypatch, raw, zone, want):
    monkeypatch.setenv(instants.LOCAL_TZ_ENV, zone)
    instants.local_tz.cache_clear()
    assert st.shown_stamp(raw) == want
    assert instants.parse_stamp(want) == instants.parse_stamp(raw).replace(microsecond=0)
    assert st.shown_stamp(raw, 10) == want[:10]


@pytest.mark.parametrize("raw", ["2026-04-30", "2026-04", "not a stamp", ""])
def test_shown_stamp_leaves_dates_and_unreadable_text_as_written(monkeypatch, raw):
    monkeypatch.setenv(instants.LOCAL_TZ_ENV, "America/Los_Angeles")
    instants.local_tz.cache_clear()
    assert st.shown_stamp(raw) == raw
    assert st.shown_stamp(None) == ""


def test_shown_stamp_without_a_zone_shows_the_stored_text(monkeypatch):
    def broken():
        raise OSError("simulated: no time zone data on this host")

    monkeypatch.setattr(st, "local_tz", broken)
    assert st.shown_stamp("2026-12-03T00:30:55+00:00") == "2026-12-03T00:30:55+00:00"


# ── (test 7) doors and tools on made-up data, in each zone ──────────────────


def _root(tmp_path, zone):
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    (root / "owner.json").write_text(json.dumps({"name": "Made-up Owner", "timezone": zone}))
    return root


@pytest.fixture(params=ZONES)
def door_root(request, tmp_path, monkeypatch):
    monkeypatch.setattr(st, "read_clock", lambda: HELD)
    return _root(tmp_path, request.param), request.param


DOORS = {
    "where_did_i_leave_off": {
        "consume": False,
        "source_instance": "made-up-reader",
        "full_content": False,
    },
    "arrive": {},
    "arrive_lineage": {"source_instance": "made-up-reader"},
    "start_here": {},
    "my_toolkit": {},
}


@pytest.mark.parametrize("door", sorted(DOORS))
def test_no_door_prints_utc_as_the_present(door_root, door):
    root, zone = door_root
    text = fx.run_door(root, door, DOORS[door])
    assert LOCAL_NOW[zone] in text.splitlines()[0]
    assert f", {zone})." in text.splitlines()[0]
    for utc_text in UTC_NOW_TEXTS:
        assert utc_text not in text, (door, utc_text)


def test_the_full_door_shows_stored_times_in_the_owner_zone(door_root):
    root, zone = door_root
    text = fx.run_door(root, "where_did_i_leave_off", DOORS["where_did_i_leave_off"])
    # The fixture's stored stamps are UTC; the door shows each as the same
    # moment in the owner's zone, with the offset.
    for stored in (fx._T_REFLECTION, fx._T_ACTIVITY, fx._T_HANDOFF):
        assert st.shown_stamp(stored) in text, stored
        assert stored not in text, stored
    assert f"shown in the same zone ({zone})" in text


def test_the_foyer_shows_its_marker_in_the_owner_zone(door_root):
    root, _zone = door_root
    text = fx.run_door(root, "arrive", {})
    assert f"({st.shown_stamp(fx._T_REFLECTION)}, inclusive)" in text


def test_showing_never_touches_the_stored_bytes(door_root):
    root, _zone = door_root
    before = {p: p.read_bytes() for p in sorted(root.rglob("*.json*")) if p.is_file()}
    for door, args in DOORS.items():
        fx.run_door(root, door, args)
    for p, old in before.items():
        assert p.read_bytes() == old, p


def test_a_stamp_quoted_inside_content_is_never_altered(tmp_path, monkeypatch):
    """The activity row converts the row's OWN stamp; the content after it is
    printed as written, a UTC stamp inside it included."""
    monkeypatch.setattr(st, "read_clock", lambda: HELD)
    root = _root(tmp_path, "Asia/Kolkata")
    quoted = "the made-up log said 2026-07-15T11:00:00+00:00 exactly"
    shard = root / "chronicle" / "insights" / "made-up" / "quoted.jsonl"
    shard.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "timestamp": "2026-11-30T12:00:00+00:00",
        "domain": "made-up",
        "content": quoted,
        "intensity": 0.5,
        "layer": "hypothesis",
    }
    shard.write_text(json.dumps(row) + "\n")
    text = fx.run_door(root, "where_did_i_leave_off", DOORS["where_did_i_leave_off"])
    assert quoted in text
    assert "[2026-11-30T17:30:00+05:30] [made-up]" in text


def test_heartbeat_tool_gives_the_present_in_local_time(door_root):
    root, zone = door_root
    payload = json.loads(fx.run_door(root, "heartbeat", {}))
    assert payload["stack_time"]["local_iso"] == LOCAL_NOW[zone]
    assert payload["stack_time"]["zone"] == zone
    # utc_iso stays, labelled as UTC, for programs; it is not the present time
    # a seat is told to take (the guide and the local fields are).
    assert LOCAL_NOW[zone] in json.dumps(payload["guide"])


def test_prior_for_turn_shows_a_honk_time_with_its_zone(monkeypatch):
    """Review LT6: the honk's clock time is converted AND says whose clock."""
    from sovereign_stack.reflexive import PerTurnPriors

    honk = {
        "level": "low",
        "pattern": "made-up-pattern",
        "timestamp": "2026-12-03T00:30:55.5+00:00",
    }
    for zone, want in (("America/New_York", "19:30"), ("Asia/Kolkata", "06:00")):
        monkeypatch.setenv(instants.LOCAL_TZ_ENV, zone)
        instants.local_tz.cache_clear()
        assert PerTurnPriors._short_time(honk["timestamp"]) == f"{want} {zone}"
        # _format_honk reads only the static _short_time from self.
        assert PerTurnPriors._format_honk(PerTurnPriors, honk).endswith(f"({want} {zone})")


def test_current_policies_shows_the_set_date_with_its_zone(monkeypatch, tmp_path):
    """Review LT6: the policy's day is on the owner's calendar AND says whose,
    in the full answer and in the boot's newest-law line."""
    from sovereign_stack.policies import PolicyRegistry

    path = tmp_path / "policies" / "policies.jsonl"
    path.parent.mkdir(parents=True)
    record = {
        "policy_id": "pol_20261203_made-up",
        "version": 1,
        "timestamp": "2026-12-03T00:30:55+00:00",  # 12-02 in New York, 12-03 in Kolkata
        "statement": "A made-up rule.",
        "domain": "made-up",
        "status": "active",
        "set_by": "made-up-owner",
        "by": "",
        "source_refs": [],
    }
    path.write_text(json.dumps(record) + "\n")
    for zone, want in (("America/New_York", "2026-12-02"), ("Asia/Kolkata", "2026-12-03")):
        monkeypatch.setenv(instants.LOCAL_TZ_ENV, zone)
        instants.local_tz.cache_clear()
        registry = PolicyRegistry(path)
        assert f"set by made-up-owner · {want} {zone}" in registry.current_policies()
        assert f"({want} {zone}, pol_20261203_made-up)" in (registry.laws_line() or "")


@pytest.mark.parametrize("zone", ZONES)
def test_the_door_clause_names_the_descent_exception_only_when_it_applies(monkeypatch, zone):
    """Review note 3: THE DESCENT shows New York time for every owner, so for
    an owner elsewhere the clause says so instead of claiming the owner's zone."""
    monkeypatch.setenv(instants.LOCAL_TZ_ENV, zone)
    instants.local_tz.cache_clear()
    line = st.stack_time_line(st.stack_time(HELD), stored_stamps=True)
    exception = " Times in THE DESCENT are America/New_York time."
    if zone == "America/New_York":
        assert exception not in line
    else:
        assert line.endswith(exception)
    assert exception not in st.stack_time_line(st.stack_time(HELD), stored_stamps=False)


def test_a_handoff_is_shown_with_its_local_time():
    from sovereign_stack.handoff import format_handoff_for_surface

    rec = {
        "timestamp": "2026-12-02T19:30:55.469905",
        "source_instance": "s",
        "source_session_id": "x",
        "note": "n",
    }
    # A naive handoff stamp (the old writer's) is New York wall clock; New York
    # is the default zone here, so it shows as that wall clock with its offset.
    assert "(session x, 2026-12-02T19:30:55-05:00)" in format_handoff_for_surface(rec)
