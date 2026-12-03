"""THE DOOR GIVES THE TIME, on the bridge (the owner's Local Time Law, part 6,
2026-12-01).

GET /api/heartbeat, GET /api/discover, the knock (POST /api/arrival/request,
GET /api/arrival/poll/{rid}) and every POST /api/call envelope carry one
additive key, `stack_time`: the present time in the owner's local time, from
the Stack's one clock function (sovereign_stack.stack_time). No key that was
there before goes away or changes, except the two prose notes that told a
seat to read the time from a UTC field (datetime_note, time_note), which now
point at stack_time.

Hermetic: the clock is held at one injected moment; the heartbeat's measured
subsystems (aperture, gate, attribution, signals) are stubbed, so no live
store is read; the upstream tool call is a fake; the arrival store is a tmp
SQLite file; the owner's zone setting is at its default.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import arrival_gate as ag  # noqa: E402
import bridge  # noqa: E402
import session_tokens as st  # noqa: E402

HELD = datetime(2026, 12, 1, 16, 35, 2, 250000, tzinfo=timezone.utc)
EXPECTED = {
    "local_iso": "2026-12-01T11:35:02-05:00",
    "plain": "Tuesday, December 1, 2026, 11:35:02 AM EST",
    "zone": "America/New_York",
    "utc_iso": "2026-12-01T16:35:02Z",
}
MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"

# Every key each route answered with BEFORE this build (read off the route
# bodies at sovereign-bridge 5d3c827).
HEARTBEAT_KEYS_BEFORE = {
    "status", "version", "aperture", "gate", "attribution", "unacked_signals",
    "caller", "tools", "tools_summary", "comms_messages", "timestamp",
    "server_time_utc", "datetime_note", "clock_synced", "drift_seconds",
    "drift_measured_at", "clock_probe_age_seconds", "source_commit",
    "working_tree_dirty", "service_start_time", "served_predates_head",
    "served_predates_head_reason", "bridge_commit", "bridge_working_tree_dirty",
    "source_note", "welcome", "arrival_gate", "next",
}
DISCOVER_KEYS_BEFORE = {
    "name", "version", "welcome", "description", "auth", "server_time_utc",
    "time_note", "endpoints", "boot_ritual", "essential_tier", "design_points",
    "protocol", "lineage", "base_url",
}
REQUEST_KEYS_BEFORE = {
    "arrival_request_id", "code", "status", "poll_interval_seconds",
    "expires_in_seconds", "request_fingerprint", "requested_scope",
    "granted_scope", "dropped_scope", "scope_note", "requested_ttl_hours",
    "granted_ttl_hours", "instructions", "notification_sent",
}


class _HeldDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return HELD if tz is not None else HELD.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _held(monkeypatch):
    """One held moment for both the bridge's own clock read and the Stack's."""
    from sovereign_stack import instants
    from sovereign_stack import stack_time as stack_clock

    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    monkeypatch.setattr(bridge, "datetime", _HeldDatetime)
    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def hermetic_heartbeat(monkeypatch):
    async def inventory():
        return {"count": 3, "names": ["arrive", "start_here", "my_toolkit"]}

    async def signals():
        return {"stubbed": True}

    monkeypatch.setattr(bridge, "get_tool_inventory", inventory)
    monkeypatch.setattr(bridge, "_measure_aperture", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_gate", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_attribution", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_signals", signals)
    monkeypatch.setattr(bridge, "CLOCK_PROBE", {})


@pytest.fixture
def client():
    return TestClient(bridge.app)


def test_the_bridge_uses_the_stacks_clock_function():
    """No second zone constant and no clock logic in the bridge: the field is
    the Stack's own function, imported."""
    assert bridge.STACK_TIME_SOURCE == "sovereign_stack.stack_time", bridge.STACK_TIME_IMPORT_ERROR
    from sovereign_stack.stack_time import stack_time

    assert bridge._stack_time_of is stack_time


def test_heartbeat_carries_stack_time_and_keeps_every_key(client, hermetic_heartbeat):
    body = client.get("/api/heartbeat").json()
    assert body["stack_time"] == EXPECTED
    # `guide` is the runway's knock (2026-12-01); tests/test_runway_knock.py.
    assert set(body) == HEARTBEAT_KEYS_BEFORE | {"stack_time", "guide"}
    # The machine-read clock fields keep their values, and name the same
    # moment as stack_time (one clock read).
    assert body["server_time_utc"] == HELD.isoformat()
    assert body["timestamp"] == HELD.timestamp()
    assert datetime.fromisoformat(body["server_time_utc"]).replace(microsecond=0) == (
        datetime.fromisoformat(body["stack_time"]["local_iso"])
    )
    assert body["status"] == "ok" and body["tools"] == 3


def test_heartbeat_note_sends_the_seat_to_stack_time(client, hermetic_heartbeat):
    note = client.get("/api/heartbeat").json()["datetime_note"]
    assert note.startswith("stack_time is Sovereign Stack time")
    assert "read it here" not in note


def test_discover_carries_stack_time_and_keeps_every_key(client):
    body = client.get("/api/discover").json()
    assert body["stack_time"] == EXPECTED
    # base_url_note: added 2026-12-01 (review fix J5), present only when no
    # public address is set in the owner's settings, as in this test.
    assert set(body) == DISCOVER_KEYS_BEFORE | {"stack_time", "guide", "base_url_note"}
    assert body["server_time_utc"] == HELD.isoformat()
    assert body["time_note"].startswith("stack_time is Sovereign Stack time")


@pytest.fixture
def call_client(monkeypatch, tmp_path):
    monkeypatch.setattr(bridge, "check_auth", lambda *a, **k: None)
    monkeypatch.setattr(bridge, "_IDEM_PATH", tmp_path / "idem.json")
    calls = []

    async def fake(tool, args, seat=None):
        calls.append(tool)
        return {"ok": True, "result": {"echo": tool}}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake)
    c = TestClient(bridge.app)
    c.calls = calls
    return c


def test_call_envelope_carries_stack_time_and_leaves_the_result_alone(call_client):
    body = call_client.post("/api/call", json={"tool": "recall_insights", "arguments": {}}).json()
    assert body["stack_time"] == EXPECTED
    assert {k: v for k, v in body.items() if k != "stack_time"} == {
        "ok": True,
        "result": {"echo": "recall_insights"},
        "duration_ms": body["duration_ms"],
    }


def test_a_replay_gets_a_fresh_time_and_the_cache_holds_none(call_client, monkeypatch, tmp_path):
    from sovereign_stack import stack_time as stack_clock

    p = {"tool": "record_insight", "arguments": {"content": "x", "domain": "d"},
         "idempotency_key": "k-door-time"}
    first = call_client.post("/api/call", json=p).json()
    later = datetime(2026, 12, 1, 23, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(stack_clock, "read_clock", lambda: later)
    again = call_client.post("/api/call", json=p).json()
    assert call_client.calls == ["record_insight"]  # replayed, not re-run
    assert again["idempotent_replay"] is True
    assert first["stack_time"] == EXPECTED
    assert again["stack_time"]["local_iso"] == "2026-12-01T18:59:59-05:00"
    assert "stack_time" not in (tmp_path / "idem.json").read_text()


def test_a_validate_only_answer_carries_stack_time(call_client):
    body = call_client.post(
        "/api/call",
        json={"tool": "record_insight", "arguments": {"content": "x"}, "validate_only": True},
    ).json()
    assert body["valid"] is True and body["stack_time"] == EXPECTED
    assert call_client.calls == []


@pytest.fixture
def arrival_client(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", "test-decide-secret")
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    # The approval links need a public address since the owner-everywhere
    # build (2026-12-01); unset, the link routes refuse (test_public_base.py).
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")

    async def no_ntfy(payload):
        return True

    async def fake_tool(tool, args, seat=None):
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "_ntfy_publish", no_ntfy)
    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    return TestClient(bridge.app)


def test_the_knock_carries_stack_time(arrival_client):
    r = arrival_client.post(
        "/api/arrival/request",
        json={"source_instance": "door-time-seat", "seat_description": "pytest seat"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["stack_time"] == EXPECTED
    assert set(body) == REQUEST_KEYS_BEFORE | {"stack_time"}


def test_every_poll_answer_carries_stack_time(arrival_client):
    rid = arrival_client.post(
        "/api/arrival/request",
        json={"source_instance": "door-time-seat", "seat_description": "pytest seat"},
    ).json()["arrival_request_id"]
    pending = arrival_client.get(f"/api/arrival/poll/{rid}").json()
    assert pending["status"] == "pending" and pending["stack_time"] == EXPECTED
    assert set(pending) == {"status", "poll_interval_seconds", "stack_time"}
    unknown = arrival_client.get("/api/arrival/poll/arq_not_a_request").json()
    assert unknown == {
        "status": "expired",
        "failure_class": "arrival_expired",
        "stack_time": EXPECTED,
    }


def test_a_disabled_gate_still_answers_like_an_unknown_route(arrival_client, monkeypatch):
    """The time is never added where the gate must be invisible."""
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "false")
    r = arrival_client.get("/api/arrival/poll/arq_x")
    assert r.status_code == 404
    assert "stack_time" not in r.json()


def test_unavailable_says_so_when_the_stack_has_no_clock(monkeypatch):
    monkeypatch.setattr(bridge, "_stack_time_of", None)
    monkeypatch.setattr(bridge, "STACK_TIME_IMPORT_ERROR", "ImportError: simulated")
    field = bridge._stack_time_field(HELD)
    assert field["local_iso"] is None and field["plain"] is None
    assert "no clock function" in field["unavailable"]
