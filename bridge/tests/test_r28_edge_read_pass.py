"""R28 A: one named edge seat may hold a read-only pass of up to seven days.

The owner's ruling R28 (2026-12-01): the single edge seat he names gets a
read-only pass lasting up to seven days; no other seat does. Which seat, and the length, come from the owner's settings
(owner.json, key `edge_seat_read_pass`). Every other pass keeps the 24-hour cap.

Each test is a statement of who gets how long a pass, before and after. The
store, the root and owner.json are made up in tmp_path; ntfy and the Stack are
stubbed; no network. The seat names are invented.
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import arrival_gate as ag  # noqa: E402
import bridge  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "made-up-master-token-0123456789abcdef-0123456789abcdef"
SECRET = "made-up-decide-secret"
EDGE = "made-up-edge-seat"
OTHER = "made-up-other-seat"


@pytest.fixture
def client(monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")

    async def no_ntfy(payload):
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", no_ntfy)

    async def fake_tool(tool, args, seat=None):
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    c = TestClient(bridge.app)
    c.root = root
    return c


def _settings(client, value):
    (client.root / "owner.json").write_text(
        value if isinstance(value, str) else json.dumps(value), encoding="utf-8"
    )


def _edge_setting(client, hours=168, seat=EDGE):
    _settings(client, {"name": "Made Up", EDGE_KEY: {"source_instance": seat, "hours": hours}})


EDGE_KEY = "edge_seat_read_pass"


def _ask(client, seat, **kw):
    r = client.post(
        "/api/arrival/request",
        json={"source_instance": seat, "seat_description": "made-up seat", **kw},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _approve_and_collect(client, rid):
    exp = int(time.time()) + 600
    params = {
        "rid": rid,
        "action": "approve",
        "exp": exp,
        "sig": ag.sign_decide(rid, "approve", exp),
    }
    assert client.post("/api/arrival/decide", params=params).status_code == 200
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["status"] == "approved", poll
    return poll


def _hours_left(poll):
    expires = datetime.fromisoformat(poll["expires_at"])
    return (expires - datetime.now(timezone.utc)).total_seconds() / 3600


# ── The edge seat ────────────────────────────────────────────────────────────


def test_edge_seat_read_pass_lasts_168_hours_and_is_read_only(client):
    _edge_setting(client)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=168)
    assert req["granted_ttl_hours"] == 168
    assert "ttl_note" not in req
    # What the owner sees before he taps carries the same hours.
    row = ag.get_request(req["arrival_request_id"])
    assert row["ttl_hours"] == 168
    push = ag.build_ntfy_message({**row, **req}, "https://bridge.example")
    assert "TTL 168h" in push["message"]
    poll = _approve_and_collect(client, req["arrival_request_id"])
    assert poll["scope"] == ["read"]
    assert 167.9 < _hours_left(poll) <= 168.0


def test_edge_seat_pass_still_cannot_write_or_open_the_full_door(client):
    _edge_setting(client)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=168)
    token = _approve_and_collect(client, req["arrival_request_id"])["session_token"]
    auth = {"Authorization": f"Bearer {token}"}
    for tool in ("record_insight", "where_did_i_leave_off"):
        r = client.post("/api/call", json={"tool": tool, "arguments": {}}, headers=auth)
        assert r.status_code == 403, (tool, r.text)
    ok = client.post("/api/call", json={"tool": "recall_insights", "arguments": {}}, headers=auth)
    assert ok.status_code == 200


def test_edge_seat_asking_read_and_write_keeps_todays_cap(client):
    _edge_setting(client)
    req = _ask(client, EDGE, requested_scope=["read", "write"], requested_ttl_hours=168)
    assert req["granted_ttl_hours"] == st.TTL_MAX_HOURS == 24


# HQ's ruling of 2026-12-02 on the open choice: the week takes effect with no
# change on the edge machine. No length named: the setting's hours. A shorter
# length named: honoured. Read plus anything else: no week.


@pytest.mark.parametrize("hours", [168, 72])
def test_edge_seat_naming_no_length_gets_the_settings_hours(client, hours):
    _edge_setting(client, hours=hours)
    req = _ask(client, EDGE, requested_scope=["read"])
    assert req["granted_ttl_hours"] == hours
    assert str(hours) in req["ttl_note"] and EDGE not in req["ttl_note"]
    row = ag.get_request(req["arrival_request_id"])
    push = ag.build_ntfy_message({**row, **req}, "https://bridge.example")
    assert f"TTL {hours}h" in push["message"]  # what he taps is what it lasts
    poll = _approve_and_collect(client, req["arrival_request_id"])
    assert poll["scope"] == ["read"]
    assert hours - 0.1 < _hours_left(poll) <= hours


def test_edge_seat_asking_no_scope_and_no_length_gets_the_week(client):
    # An empty ask is granted read alone (the documented default).
    _edge_setting(client)
    r = client.post(
        "/api/arrival/request", json={"source_instance": EDGE, "seat_description": "made-up"}
    )
    assert r.status_code == 201, r.text
    assert r.json()["granted_ttl_hours"] == 168


@pytest.mark.parametrize("named", [1, 6, 24, 100])
def test_edge_seat_naming_a_shorter_length_gets_what_it_asked(client, named):
    _edge_setting(client)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=named)
    assert req["granted_ttl_hours"] == named
    assert "ttl_note" not in req
    poll = _approve_and_collect(client, req["arrival_request_id"])
    assert named - 0.1 < _hours_left(poll) <= named


@pytest.mark.parametrize(
    "scope", [["read", "write"], ["read", "session"], ["read", "not-a-scope"], ["write"]]
)
@pytest.mark.parametrize("named", [None, 168])
def test_edge_seat_asking_beyond_read_gets_no_week(client, scope, named):
    _edge_setting(client)
    kw = {"requested_scope": scope}
    if named is not None:
        kw["requested_ttl_hours"] = named
    req = _ask(client, EDGE, **kw)
    # Exactly what any other seat gets for the same ask.
    other = _ask(client, OTHER, **kw)
    assert req["granted_ttl_hours"] == other["granted_ttl_hours"]
    assert req["granted_ttl_hours"] == (st.TTL_DEFAULT_HOURS if named is None else 24)
    assert "ttl_note" not in req


def test_another_seat_naming_no_length_keeps_the_default(client):
    _edge_setting(client)
    req = _ask(client, OTHER, requested_scope=["read"])
    assert req["granted_ttl_hours"] == st.TTL_DEFAULT_HOURS
    assert req["requested_ttl_hours"] == st.TTL_DEFAULT_HOURS  # reported as before


def test_a_setting_above_a_week_is_held_to_a_week_and_says_so(client):
    _edge_setting(client, hours=500)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=999)
    assert req["granted_ttl_hours"] == st.EDGE_READ_PASS_MAX_HOURS == 168
    assert "168" in req["ttl_note"] and EDGE not in req["ttl_note"]


# ── Everyone else ────────────────────────────────────────────────────────────


def test_another_seat_keeps_24_hours(client):
    _edge_setting(client)
    req = _ask(client, OTHER, requested_scope=["read"], requested_ttl_hours=168)
    assert req["granted_ttl_hours"] == 24
    poll = _approve_and_collect(client, req["arrival_request_id"])
    assert 23.9 < _hours_left(poll) <= 24.0


# Review round 1, AC6: the name is compared exactly as stored and as sent.
@pytest.mark.parametrize(
    "padded", [" " + EDGE, EDGE + " ", "\t" + EDGE, EDGE + "\n", " " + EDGE + " "]
)
@pytest.mark.parametrize("named", [None, 168])
def test_a_padded_name_is_another_seat(client, padded, named):
    _edge_setting(client)
    kw = {"requested_scope": ["read"]}
    if named is not None:
        kw["requested_ttl_hours"] = named
    req = _ask(client, padded, **kw)
    assert req["granted_ttl_hours"] == (st.TTL_DEFAULT_HOURS if named is None else 24)
    assert "ttl_note" not in req


@pytest.mark.parametrize("padded", [" " + EDGE, EDGE + " ", "\t" + EDGE, EDGE + "\n"])
def test_a_padded_setting_matches_no_plain_name(client, padded):
    _edge_setting(client, seat=padded)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=168)
    assert req["granted_ttl_hours"] == 24


@pytest.mark.parametrize(
    "settings",
    [
        None,  # no owner.json
        "{not json",
        {"name": "Made Up"},  # no key
        {EDGE_KEY: {"source_instance": EDGE}},  # no hours
        {EDGE_KEY: {"source_instance": EDGE, "hours": "168"}},
        {EDGE_KEY: {"source_instance": EDGE, "hours": True}},
        {EDGE_KEY: {"source_instance": "", "hours": 168}},
        {EDGE_KEY: {"source_instance": EDGE.upper(), "hours": 168}},
        {EDGE_KEY: ["not", "an", "object"]},
    ],
)
def test_without_a_usable_setting_the_edge_seat_keeps_24_hours(client, settings):
    if settings is not None:
        _settings(client, settings)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=168)
    assert req["granted_ttl_hours"] == 24


def test_the_masters_admin_mint_keeps_todays_cap_for_the_edge_seat(client):
    _edge_setting(client)
    r = client.post(
        "/api/admin/tokens/mint",
        json={"scope": ["read"], "ttl_hours": 168, "source_instance": EDGE},
        headers={"Authorization": f"Bearer {MASTER}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ttl_hours"] == 24


def test_the_cap_is_read_again_at_release(client):
    # The ask was made under the setting; the setting is gone by the tap. The
    # pass then lasts what any other seat's would, never more than is true now.
    _edge_setting(client)
    req = _ask(client, EDGE, requested_scope=["read"], requested_ttl_hours=168)
    _settings(client, {"name": "Made Up"})
    poll = _approve_and_collect(client, req["arrival_request_id"])
    assert 23.9 < _hours_left(poll) <= 24.0
