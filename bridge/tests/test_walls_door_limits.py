"""The public doors' limits (the hardening of 2026-12-18).

What these tests hold the bridge to:

1. The arrival door's pending cap is per requesting address, with a backstop
   over all outside addresses that the house's own seats never meet. The
   `STEP-UP:` label gives an outside caller no second pool, and no caller a
   second hourly budget. A request voided by fast polling keeps its slot.
2. One hourly ceiling on phone notifications caused by requests from outside,
   enforced where a request's push is sent, covering arrival requests and
   connector approvals. Requests that start on this machine are not counted.
3. Length caps on the text fields of both request kinds, and a size cap on a
   body that arrives from outside with no credential.

A request "from outside" is one that carries the tunnel's client-address
header. The store is a temporary SQLite file; no push leaves the test.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import approval_gate as apg  # noqa: E402
import arrival_gate as ag  # noqa: E402
import bridge  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SECRET = "test-decide-secret"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.setenv("NTFY_TOPIC", "made-up-topic-for-tests")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")
    bridge._rate_buckets.clear()
    bridge._public_push_times.clear()
    bridge._public_push_by_address.clear()

    sent = []

    async def fake_publish(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", fake_publish)

    async def fake_tool(tool, args, seat=None):
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    c = TestClient(bridge.app)
    c.sent = sent
    return c


def _outside(addr):
    """Headers of a request that came through the tunnel from `addr`."""
    return {"cf-connecting-ip": addr}


def _ask(client, n, addr=None, desc=None, **kw):
    return client.post(
        "/api/arrival/request",
        json={
            "source_instance": f"seat-{n}",
            "seat_description": desc if desc is not None else f"pairing {n}",
            **kw,
        },
        headers=_outside(addr) if addr else {},
    )


def _rows():
    with ag._connect() as conn:
        return conn.execute("SELECT COUNT(*) c FROM arrival_requests").fetchone()["c"]


def _close_all():
    """Take every row out of 'pending' without touching created_at, so the
    hourly counter still sees them."""
    with ag._connect() as conn:
        conn.execute("UPDATE arrival_requests SET status='denied' WHERE status='pending'")


# ── 1: pending caps per requesting address ───────────────────────────────────


def test_three_pending_from_one_outside_address_do_not_refuse_another_address(client):
    for n in range(3):
        assert _ask(client, n, "198.51.100.1").status_code == 201
    fourth = _ask(client, 3, "198.51.100.1")
    assert fourth.status_code == 429
    assert fourth.json()["failure_class"] == "rate_limited"
    assert "3 of 3" in fourth.json()["detail"]
    # Another outside address, and the house's own connector, still get in.
    assert _ask(client, 4, "198.51.100.2").status_code == 201
    local = _ask(client, 5, desc="STEP-UP: 'tool' [s] — claude.ai connector")
    assert local.status_code == 201, local.text


def test_two_outside_addresses_filling_their_own_caps_lock_nobody_else_out(client):
    for addr in ("198.51.100.1", "198.51.100.2"):
        for n in range(3):
            assert _ask(client, f"{addr}-{n}", addr).status_code == 201
    assert _ask(client, "third", "198.51.100.3").status_code == 201
    assert _ask(client, "house").status_code == 201


def test_the_step_up_label_gives_an_outside_address_no_second_pool(client):
    for n in range(3):
        assert _ask(client, n, "198.51.100.9").status_code == 201
    labelled = _ask(client, 9, "198.51.100.9", desc="STEP-UP: 'x' [y] — not the connector")
    assert labelled.status_code == 429
    assert "3 of 3" in labelled.json()["detail"]


def test_the_backstop_counts_outside_rows_only_and_never_refuses_the_house(client, monkeypatch):
    # Two addresses' worth, so the test stays small; the real figure is asserted below.
    monkeypatch.setattr(ag, "MAX_PENDING_PUBLIC_TOTAL", 6)
    for a in range(2):
        for n in range(3):
            assert _ask(client, f"{a}-{n}", f"198.51.100.{a + 1}").status_code == 201
    refused = _ask(client, "late", "198.51.100.50")
    assert refused.status_code == 429
    assert "6 of 6" in refused.json()["detail"]
    assert "outside" in refused.json()["detail"]
    # The house's own asks are not counted in it and not refused by it.
    for n in range(3):
        assert _ask(client, f"house-{n}").status_code == 201


def test_the_backstop_is_the_approval_gates_figure_and_needs_many_addresses():
    assert ag.MAX_PENDING_PUBLIC_TOTAL == apg.MAX_PENDING_GLOBAL == 50
    assert ag.MAX_PENDING_PUBLIC_TOTAL // ag.MAX_PENDING_PER_ADDRESS >= 16


def test_the_label_does_not_double_an_addresses_hourly_budget(client, monkeypatch):
    # With no notification topic set, pushes are not counted, so the arrival
    # door's own hourly budget is the limit that binds. (With a topic, an
    # outside address meets its share of the notification ceiling first; that
    # is test_one_outside_address_cannot_use_up_the_ceiling_by_itself.)
    monkeypatch.delenv("NTFY_TOPIC")
    assert ag.MAX_CREATES_PER_HOUR_PER_IP == 10
    for n in range(10):
        desc = f"STEP-UP: 't{n}' [s] — labelled" if n % 2 else None
        assert _ask(client, n, "198.51.100.7", desc=desc).status_code == 201
        _close_all()
    for desc in (None, "STEP-UP: 'again' [s] — labelled"):
        r = _ask(client, 99, "198.51.100.7", desc=desc)
        assert r.status_code == 429
        assert "hourly" in r.json()["detail"] and "10 of 10" in r.json()["detail"]


def test_the_hourly_budget_is_one_budget_for_the_house_address_too(client):
    for n in range(5):
        assert _ask(client, n).status_code == 201
        assert _ask(client, f"su-{n}", desc=f"STEP-UP: 't{n}' [s] — c").status_code == 201
        _close_all()
    assert _ask(client, "eleventh").status_code == 429
    assert _ask(client, "eleventh-su", desc="STEP-UP: 'z' [s] — c").status_code == 429


def test_a_request_voided_by_fast_polling_keeps_its_slot_until_its_window_ends(client):
    rids = []
    for n in range(3):
        r = _ask(client, n, "198.51.100.4")
        assert r.status_code == 201
        rids.append(r.json()["arrival_request_id"])
    last = None
    for _ in range(6):  # the first poll sets the clock; the next five are too fast
        last = client.get(f"/api/arrival/poll/{rids[0]}").json()
    assert last["status"] == "expired" and "voided" in last.get("note", "")
    # The voided row no longer waits for a decision, and its slot is not free.
    again = _ask(client, "after-void", "198.51.100.4")
    assert again.status_code == 429, again.text
    # Once its own 15 minutes are over, the slot is free like any expired row's.
    with ag._connect() as conn:
        conn.execute(
            "UPDATE arrival_requests SET created_at = datetime(created_at, ?) WHERE rid = ?",
            (f"-{ag.PENDING_WINDOW_SECONDS + 1} seconds", rids[0]),
        )
    assert _ask(client, "after-window", "198.51.100.4").status_code == 201


def test_the_origin_of_each_request_is_stored(client):
    a = _ask(client, 1, "198.51.100.8").json()["arrival_request_id"]
    b = _ask(client, 2).json()["arrival_request_id"]
    assert ag.get_request(a)["origin"] == "public"
    assert ag.get_request(b)["origin"] == "local"


# ── 2: one hourly ceiling on notifications caused from outside ───────────────


def _fill_the_ceiling(client):
    n = 0
    addr = 0
    while n < bridge.PUBLIC_PUSHES_PER_HOUR:
        addr += 1
        for _ in range(ag.MAX_PENDING_PER_ADDRESS):
            if n == bridge.PUBLIC_PUSHES_PER_HOUR:
                break
            assert _ask(client, f"fill-{n}", f"203.0.113.{addr}").status_code == 201
            n += 1
    return addr


def test_the_ceiling_stops_outside_pushes_and_says_so(client, caplog):
    assert bridge.PUBLIC_PUSHES_PER_HOUR == 12
    _fill_the_ceiling(client)
    assert len(client.sent) == 12
    before = _rows()
    with caplog.at_level("WARNING"):
        r = _ask(client, "one-too-many", "203.0.113.200")
    assert r.status_code == 429
    body = r.json()
    assert body["failure_class"] == "rate_limited"
    assert "12 of 12" in body["detail"] and "notification" in body["detail"]
    assert int(r.headers["retry-after"]) > 0
    assert _rows() == before, "nothing is stored when no push can be sent"
    assert len(client.sent) == 12
    assert any("12 of 12" in rec.getMessage() for rec in caplog.records)


def test_a_flood_from_outside_does_not_stop_the_houses_own_requests(client):
    _fill_the_ceiling(client)
    r = _ask(client, "house", desc="STEP-UP: 'tool' [s] — claude.ai connector")
    assert r.status_code == 201, r.text
    assert r.json()["notification_sent"] is True
    assert len(client.sent) == 13


def test_the_same_ceiling_covers_connector_approvals(client):
    _fill_the_ceiling(client)
    body = {"client_id": "c1", "redirect_uri": "https://claude.ai/api/mcp/auth_callback"}
    auth = {"Authorization": f"Bearer {MASTER}"}
    outside = client.post(
        "/api/approval/request", json={**body, "requester_ip": "203.0.113.77"}, headers=auth
    )
    assert outside.status_code == 429
    assert "12 of 12" in outside.json()["detail"]
    house = client.post(
        "/api/approval/request", json={**body, "requester_ip": "127.0.0.1"}, headers=auth
    )
    assert house.status_code == 201, house.text
    assert len(client.sent) == 13


def test_an_approval_from_outside_spends_from_the_same_ceiling(client):
    auth = {"Authorization": f"Bearer {MASTER}"}
    r = client.post(
        "/api/approval/request",
        json={"client_id": "c1", "redirect_uri": "https://claude.ai/cb", "requester_ip": "203.0.113.5"},
        headers=auth,
    )
    assert r.status_code == 201
    assert len(bridge._public_push_times) == 1
    assert _ask(client, 1, "203.0.113.6").status_code == 201
    assert len(bridge._public_push_times) == 2


def test_the_ceiling_frees_as_the_hour_passes(client):
    _fill_the_ceiling(client)
    assert _ask(client, "refused", "203.0.113.201").status_code == 429
    aged = [t - 3601 for t in bridge._public_push_times]
    bridge._public_push_times.clear()
    bridge._public_push_times.extend(aged)
    for times in bridge._public_push_by_address.values():
        old = [t - 3601 for t in times]
        times.clear()
        times.extend(old)
    assert _ask(client, "admitted", "203.0.113.201").status_code == 201
    assert len(bridge._public_push_by_address) == 1, "aged-out addresses are dropped"


def test_one_outside_address_cannot_use_up_the_ceiling_by_itself(client):
    assert bridge.PUBLIC_PUSHES_PER_HOUR_PER_ADDRESS == 4
    assert bridge.PUBLIC_PUSHES_PER_HOUR == 3 * bridge.PUBLIC_PUSHES_PER_HOUR_PER_ADDRESS
    auth = {"Authorization": f"Bearer {MASTER}"}
    greedy = "203.0.113.66"
    # Three arrival requests and one connector approval: four pushes, both doors.
    for n in range(3):
        assert _ask(client, f"g{n}", greedy).status_code == 201
    _close_all()
    approval = {"client_id": "c1", "redirect_uri": "https://claude.ai/cb", "requester_ip": greedy}
    assert client.post("/api/approval/request", json=approval, headers=auth).status_code == 201
    assert len(client.sent) == 4
    before = _rows()
    for r in (
        _ask(client, "g-more", greedy),
        client.post("/api/approval/request", json={**approval, "client_id": "c2"}, headers=auth),
    ):
        assert r.status_code == 429
        assert "4 of 4" in r.json()["detail"] and "this address" in r.json()["detail"]
        assert int(r.headers["retry-after"]) > 0
    assert _rows() == before and len(client.sent) == 4
    # Everyone else still has the rest of the hour.
    assert _ask(client, "other", "203.0.113.67").status_code == 201


def test_a_duplicate_ask_sends_no_push_and_spends_nothing(client):
    first = _ask(client, 1, "203.0.113.9")
    second = _ask(client, 1, "203.0.113.9")
    assert first.status_code == second.status_code == 201
    assert second.json()["duplicate_of_recent_request"] is True
    assert len(client.sent) == 1 and len(bridge._public_push_times) == 1


def test_with_no_topic_configured_nothing_is_counted(client, monkeypatch):
    monkeypatch.delenv("NTFY_TOPIC")
    assert _ask(client, 1, "203.0.113.10").status_code == 201
    assert len(bridge._public_push_times) == 0


def test_both_request_routes_send_their_push_through_the_one_place():
    import inspect

    for route in (bridge.arrival_request, bridge.approval_request):
        src = inspect.getsource(route)
        assert "_notify_owner(" in src and "_ntfy_publish(" not in src


# ── 3: field lengths and the body size of a request with no credential ───────


@pytest.mark.parametrize(
    "field,limit",
    [("source_instance", "SOURCE_INSTANCE_MAX"), ("seat_description", "SEAT_DESCRIPTION_MAX")],
)
def test_an_over_long_arrival_field_is_refused_in_plain_words(client, field, limit):
    cap = getattr(ag, limit)
    ok = client.post("/api/arrival/request", json={field: "a" * cap})
    assert ok.status_code == 201, ok.text
    before = _rows()
    r = client.post("/api/arrival/request", json={field: "a" * (cap + 1)})
    assert r.status_code == 422
    text = " ".join(r.json()["detail"])
    assert field in text and str(cap) in text
    assert _rows() == before


def test_the_field_caps_are_set_from_the_longest_values_on_record():
    # Measured 2026-12-18 in the house's own store: the longest values were
    # 120, 296, 154, 29, 93, 38, 13.
    assert ag.SOURCE_INSTANCE_MAX >= 2 * 120
    assert ag.SEAT_DESCRIPTION_MAX >= 2 * 296
    assert apg.SUMMARY_MAX >= 2 * 154
    assert apg.CLIENT_ID_MAX >= 2 * 29
    assert apg.REDIRECT_URI_MAX >= 2 * 93
    assert apg.AUDIENCE_MAX >= 2 * 38
    assert apg.CODE_MAX >= 2 * 13


@pytest.mark.parametrize(
    "field,limit",
    [
        ("summary", "SUMMARY_MAX"),
        ("client_id", "CLIENT_ID_MAX"),
        ("redirect_uri", "REDIRECT_URI_MAX"),
        ("audience", "AUDIENCE_MAX"),
        ("code", "CODE_MAX"),
    ],
)
def test_an_over_long_approval_field_is_refused(client, field, limit):
    cap = getattr(apg, limit)
    body = {"client_id": "c1", "redirect_uri": "https://claude.ai/cb", field: "a" * (cap + 1)}
    r = client.post(
        "/api/approval/request", json=body, headers={"Authorization": f"Bearer {MASTER}"}
    )
    assert r.status_code == 422
    assert len(client.sent) == 0


def test_the_largest_arrival_body_the_caps_allow_fits_under_the_body_cap():
    largest = {
        "source_instance": "a" * ag.SOURCE_INSTANCE_MAX,
        "seat_description": "a" * ag.SEAT_DESCRIPTION_MAX,
        "requested_scope": ["read", "write", "session", "owner"],
        "scope": ["read", "write", "session", "owner"],
        "owner_pubkey": "A" * 88,  # a P-256 public key, X9.63, in base64
        "key_id": "k" * 64,
        "requested_ttl_hours": 168,
        "request_fingerprint": "f" * ag.REQUEST_FINGERPRINT_MAX,
    }
    size = len(json.dumps(largest).encode())
    assert size < bridge.PUBLIC_UNAUTH_BODY_MAX
    # The cap is the next power of two above twice that body: room, not a guess.
    assert bridge.PUBLIC_UNAUTH_BODY_MAX >= 2 * size
    assert bridge.PUBLIC_UNAUTH_BODY_MAX < 4 * size


def test_a_body_over_the_cap_from_outside_with_no_credential_is_refused(client, caplog):
    before = _rows()
    big = {"source_instance": "x", "seat_description": "y" * (bridge.PUBLIC_UNAUTH_BODY_MAX + 10)}
    with caplog.at_level("WARNING"):
        r = client.post("/api/arrival/request", json=big, headers=_outside("203.0.113.30"))
    assert r.status_code == 413
    assert str(bridge.PUBLIC_UNAUTH_BODY_MAX) in r.json()["detail"]
    assert r.json()["failure_class"] == "too_large"
    assert _rows() == before
    assert any("body" in rec.getMessage() for rec in caplog.records)


def test_a_body_sent_in_chunks_with_no_length_is_cut_at_the_cap(client):
    def chunks():
        yield b'{"source_instance": "x", "seat_description": "'
        for _ in range(bridge.PUBLIC_UNAUTH_BODY_MAX // 512 + 2):
            yield b"y" * 512
        yield b'"}'

    before = _rows()
    r = client.post(
        "/api/arrival/request",
        content=chunks(),
        headers={**_outside("203.0.113.31"), "content-type": "application/json"},
    )
    assert r.status_code == 413
    assert _rows() == before


def test_the_body_cap_does_not_apply_to_a_caller_whose_credential_verifies(client):
    big = "z" * (bridge.PUBLIC_UNAUTH_BODY_MAX * 2)
    body = {"tool": "recall_insights", "arguments": {"query": big}}
    r = client.post(
        "/api/call",
        json=body,
        headers={**_outside("203.0.113.32"), "Authorization": f"Bearer {MASTER}"},
    )
    assert r.status_code == 200, r.text
    # A live session pass verifies too.
    minted = st.mint(scope=["read"], ttl_hours=1, label="test", source_instance="t")
    r2 = client.post(
        "/api/call",
        json=body,
        headers={
            **_outside("203.0.113.33"),
            "Authorization": f"Bearer {minted['session_token']}",
        },
    )
    assert r2.status_code == 200, r2.text


@pytest.mark.parametrize(
    "presented",
    [
        "x",
        "Bearer not-the-credential-0123456789abcdef0123456789abcdef",
        "Bearer svs_made-up-session-pass-that-was-never-minted-000000",
        "Basic dXNlcjpwYXNz",
    ],
)
def test_a_credential_header_that_does_not_verify_does_not_lift_the_body_cap(client, presented):
    before = _rows()
    big = {"source_instance": "x", "seat_description": "y" * (bridge.PUBLIC_UNAUTH_BODY_MAX + 10)}
    for path, body in (
        ("/api/arrival/request", big),
        ("/api/call", {"tool": "record_insight", "arguments": {"content": "y" * 9000, "domain": "d"}}),
    ):
        r = client.post(
            path, json=body, headers={**_outside("203.0.113.34"), "Authorization": presented}
        )
        assert r.status_code == 413, (path, r.status_code, r.text[:200])
    assert _rows() == before


def test_the_body_cap_does_not_apply_to_requests_that_start_on_this_machine(client):
    # No tunnel header: the field cap refuses it in plain words, not the size cap.
    big = {"seat_description": "y" * (bridge.PUBLIC_UNAUTH_BODY_MAX + 10)}
    r = client.post("/api/arrival/request", json=big)
    assert r.status_code == 422
