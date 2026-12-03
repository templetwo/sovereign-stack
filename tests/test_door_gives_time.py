"""THE DOOR GIVES THE TIME (Local Time Law, part 6, 2026-12-01).

Every door of the Stack prints the Sovereign Stack time line FIRST, exactly
once, and changes nothing else in its text; the heartbeat tool carries the
same time as fields; a door's own "Generated" stamp is shown in the owner's
local time, so no door states the present time twice in two zones.

Hermetic: every door runs against the synthetic fixture root of
tests/_phase4_fixture.py (a tmp directory; the scribe is stubbed), and the
clock is held at one injected moment.

The clock module is imported LAZILY on purpose: on a tree without it these
tests must go RED on their assertions (the door's text does not begin with the
line), not error at collection, so the same file shows the change is needed.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest

from sovereign_stack import instants
from tests import _phase4_fixture as fx

HELD = datetime(2026, 12, 1, 16, 35, 2, 123456, tzinfo=timezone.utc)

LINE = (
    "SOVEREIGN STACK TIME: Tuesday, December 1, 2026, 11:35:02 AM EST "
    "(2026-12-01T11:35:02-05:00, America/New_York). This is the present time in "
    "the owner's local time. Take your time from this line and from the Stack after "
    "it, from no other clock or zone; if you cannot read it, say so and do not guess."
)
# Since the Local Time Law's part 3 (2026-12-02) the doors show stored times
# in the owner's zone; the clause says so and names the zone.
STORED = (
    " Times of stored entries on this page are shown in the same zone (America/New_York); "
    "each entry keeps the stamp it was written with."
)

# door name -> (arguments, carries the stored-stamps clause)
ARRIVAL_DOORS = {
    "where_did_i_leave_off": (
        {"consume": False, "source_instance": "door-time-reader", "full_content": False},
        True,
    ),
    "arrive": ({}, True),
    "arrive_lineage": ({"source_instance": "door-time-reader"}, True),
}
PLAIN_DOORS = {"start_here": {}, "my_toolkit": {}}


@pytest.fixture(autouse=True)
def _held_clock(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    try:
        from sovereign_stack import stack_time as stack_clock
    except ImportError:  # the untouched tree: let the assertions say so
        stack_clock = None
    if stack_clock is not None:
        monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def root(tmp_path):
    r = tmp_path / ".sovereign"
    fx.build_fixture(r)
    return r


def _expected_line(stored: bool) -> str:
    return LINE + (STORED if stored else "")


@pytest.mark.parametrize("door", sorted(ARRIVAL_DOORS))
def test_an_arrival_door_begins_with_the_line_exactly_once(root, door):
    args, stored = ARRIVAL_DOORS[door]
    text = fx.run_door(root, door, args)
    assert text.startswith(_expected_line(stored) + "\n\n"), text[:400]
    assert text.count("SOVEREIGN STACK TIME:") == 1


@pytest.mark.parametrize("door", sorted(PLAIN_DOORS))
def test_a_plain_door_begins_with_the_line_exactly_once(root, door):
    text = fx.run_door(root, door, PLAIN_DOORS[door])
    assert text.startswith(_expected_line(False) + "\n\n"), text[:400]
    assert text.count("SOVEREIGN STACK TIME:") == 1


def test_start_here_is_otherwise_unchanged(root):
    from sovereign_stack import server

    text = fx.run_door(root, "start_here", {})
    # The guide block opens start_here since the runway's addendum 2
    # (2026-12-01); tests/test_runway.py pins it.
    assert text == (
        _expected_line(False) + "\n\n" + server._start_here_guide() + server._start_here_text()
    )


@pytest.mark.parametrize(
    "args", [{}, {"tier": "all"}, {"intent": "write"}, {"include_schema": True}]
)
def test_my_toolkit_is_otherwise_unchanged(root, args):
    from sovereign_stack import server

    text = fx.run_door(root, "my_toolkit", args)
    tools = asyncio.run(server.list_tools())
    expected = server._format_toolkit(
        tools,
        tier=args.get("tier", server.TIER_ESSENTIAL),
        intent=args.get("intent"),
        category_filter=args.get("category"),
        include_schema=args.get("include_schema", False),
    )
    assert text == _expected_line(False) + "\n\n" + expected


@pytest.mark.parametrize("door", sorted(ARRIVAL_DOORS))
def test_an_arrival_door_adds_the_line_and_nothing_else(root, door, monkeypatch):
    """The same door, same fixture, same held clock, run once as built and
    once with the line-adding step made the identity: the two differ by the
    line and its blank line, and by nothing else. (That the rest equals the
    doors BEFORE this build, modulo the AS OF block, is pinned by the pristine
    goldens in tests/test_phase4_boot_arrival_state.py, whose normalizer strips
    this line as an intended addition.)"""
    from sovereign_stack import server, spiral

    # HOLD THE SPIRAL SESSION ID for both renders (HQ, 2026-12-01). run_door
    # gives each render a fresh SpiralState, whose id ("spiral_YYYYMMDD_HHMMSS")
    # is minted from the wall clock, not the Stack's held clock; the doors
    # print it as "Session: ...". Two renders that straddled a real second
    # differed on that one line, about one run in twenty. The held id makes
    # both renders print the same line; no door's output is changed.
    class _HeldSessionSpiral(spiral.SpiralState):
        def __init__(self, session_id=None):
            super().__init__(session_id or "spiral_20261201_113502")

    monkeypatch.setattr(spiral, "SpiralState", _HeldSessionSpiral)

    args, stored = ARRIVAL_DOORS[door]
    with_line = fx.run_door(root, door, args)
    monkeypatch.setattr(server, "_door_text", lambda text, moment, *, stored_stamps: text)
    without = fx.run_door(root, door, args)
    assert with_line == _expected_line(stored) + "\n\n" + without


@pytest.mark.parametrize("door", sorted(ARRIVAL_DOORS))
def test_the_door_own_generated_stamp_is_local_and_the_same_moment(root, door):
    """ADDENDUM 1: the AS OF "Generated" stamp is the door's own present time,
    so it is shown in the owner's local time, from the same clock read as the
    line; no "Generated: ...Z" remains."""
    args, _stored = ARRIVAL_DOORS[door]
    text = fx.run_door(root, door, args)
    assert "\n  Generated: 2026-12-01T11:35:02-05:00\n" in text
    generated = [ln for ln in text.splitlines() if ln.startswith("  Generated: ")]
    assert generated == ["  Generated: 2026-12-01T11:35:02-05:00"]


def test_the_projection_keeps_its_utc_generated_at_for_machines(root):
    """state.generated_at is read by code (descent's due check, the projection
    contract), so it stays UTC 'Z'; only the rendered line moved."""
    from sovereign_stack import arrival_state as ast_mod

    with fx._patched_singletons(root):
        from sovereign_stack import server

        state = ast_mod.build_arrival_state(
            root,
            reader="door-time-reader",
            profile="foyer",
            experiential=server.experiential,
            handoff_engine=server.handoff_engine,
            reflexive_surface=server.reflexive_surface,
            spiral_summary=server.spiral_state.get_summary(),
            now_fn=lambda: HELD,
        )
    assert state.generated_at == "2026-12-01T16:35:02.123456Z"
    assert "  Generated: 2026-12-01T11:35:02-05:00" in ast_mod._render_as_of(state)


def test_an_unknown_argument_warning_goes_under_the_line_not_above_it(root):
    text = fx.run_door(root, "arrive", {"not_a_real_argument": 1})
    first, second = text.split("\n\n", 2)[:2]
    assert first == _expected_line(True)
    assert second.startswith("warnings: ")
    assert "not_a_real_argument" in second


def test_the_heartbeat_tool_carries_the_time_as_fields(root):
    payload = json.loads(fx.run_door(root, "heartbeat", {}))
    assert payload["stack_time"] == {
        "local_iso": "2026-12-01T11:35:02-05:00",
        "plain": "Tuesday, December 1, 2026, 11:35:02 AM EST",
        "zone": "America/New_York",
        "utc_iso": "2026-12-01T16:35:02Z",
    }
    for key in (
        "status",
        "version",
        "tools",
        "unacked_signals",
        "caller_identity_channel",
        "grounding",
        "route",
    ):
        assert key in payload


def test_the_grok_welcome_door_gives_the_time_in_local_time():
    from grok_bridge.tool_adapter import call_grok_welcome

    out = asyncio.run(call_grok_welcome())
    assert out[0].text.startswith(_expected_line(False) + "\n\n")
    assert out[0].text.count("SOVEREIGN STACK TIME:") == 1
    payload = json.loads(out[1].text.split("\n", 1)[1])
    assert payload["served_at"] == "2026-12-01T11:35:02-05:00"
