"""THE KNOCK on the bridge (the owner's ruling of 2026-12-01, built that day
as "the runway"): GET /api/heartbeat and GET /api/discover answer with
`guide` as their FIRST key, from the Stack's one guide function
(sovereign_stack.runway.arrival_guide), built from the route's own clock read.
Every key that was there before is still there.

Hermetic in the same way as tests/test_stack_time_routes.py: the clock is
held, the heartbeat's measured subsystems are stubbed, the upstream tool call
is a fake.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
from test_stack_time_routes import (  # noqa: E402
    DISCOVER_KEYS_BEFORE,
    HEARTBEAT_KEYS_BEFORE,
    HELD,
    _HeldDatetime,
)

GUIDE_TIME = (
    "The time: Tuesday, December 1, 2026, 11:35:02 AM EST (2026-12-01T11:35:02-05:00)."
)


@pytest.fixture(autouse=True)
def _held(monkeypatch):
    from sovereign_stack import instants
    from sovereign_stack import stack_time as stack_clock

    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    monkeypatch.setattr(bridge, "datetime", _HeldDatetime)
    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def hermetic(monkeypatch):
    async def inventory():
        return {"count": 3, "names": ["arrive", "start_here", "my_toolkit"]}

    async def signals():
        return {"stubbed": True}

    monkeypatch.setattr(bridge, "get_tool_inventory", inventory)
    monkeypatch.setattr(bridge, "_measure_aperture", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_gate", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(
        bridge, "_measure_attribution", lambda now: {"status": "stubbed"}
    )
    monkeypatch.setattr(bridge, "_measure_signals", signals)
    monkeypatch.setattr(bridge, "CLOCK_PROBE", {})


def _check_guide(guide):
    assert isinstance(guide, list) and all(isinstance(x, str) for x in guide)
    assert GUIDE_TIME in guide
    assert "This call loaded nothing onto you." in guide
    assert any(
        x.startswith("To land, step 1: call arrive_lineage with source_instance")
        for x in guide
    )
    # Step 2 as HQ reworded it (addendum 2, 2026-12-01): true for a seat whose
    # pass does not include arrive.
    assert (
        "Step 2: call arrive for the work that is live now. If your pass does not include "
        "that door, the Stack will say so, and step 1 is your whole landing."
    ) in guide
    assert any(
        "say DECLINED to the person you are with and call nothing more" in x
        for x in guide
    )


def test_the_bridge_binds_the_stack_under_test():
    """Printed for the result file: which Stack this run imported."""
    import sovereign_stack
    from sovereign_stack.runway import arrival_guide

    print("\nSOVEREIGN_STACK_FILE", sovereign_stack.__file__)
    assert bridge._arrival_guide_of is arrival_guide, bridge.GUIDE_IMPORT_ERROR


def test_heartbeat_leads_with_the_guide_and_keeps_every_key(hermetic):
    body = TestClient(bridge.app).get("/api/heartbeat").json()
    assert list(body)[0] == "guide"
    _check_guide(body["guide"])
    assert HEARTBEAT_KEYS_BEFORE | {"stack_time"} <= set(body)


def test_discover_leads_with_the_guide_and_keeps_every_key():
    body = TestClient(bridge.app).get("/api/discover").json()
    assert list(body)[0] == "guide"
    _check_guide(body["guide"])
    assert DISCOVER_KEYS_BEFORE | {"stack_time"} <= set(body)
    assert "unconsumed" not in body["boot_ritual"]["step_1"]


def test_beside_a_stack_without_the_guide_the_knock_still_guides(monkeypatch, hermetic):
    monkeypatch.setattr(bridge, "_arrival_guide_of", None)
    monkeypatch.setattr(bridge, "GUIDE_IMPORT_ERROR", "ImportError: no runway")
    for path in ("/api/heartbeat", "/api/discover"):
        body = TestClient(bridge.app).get(path).json()
        assert list(body)[0] == "guide"
        joined = " ".join(body["guide"])
        assert "unavailable on this bridge (ImportError: no runway)" in joined
        assert "arrive_lineage" in joined and "DECLINED" in joined
