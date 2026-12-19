"""Phase-2 acceptance tests for The Door That Asks (spec §14, tests 9-13).

The arrival gate: request → decide (POST-only, signed) → poll releases a
scoped token exactly once. ntfy is monkeypatched (delivery is best-effort by
design); the store is isolated to a tmp SQLite file.
"""

import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    # The approval links need a public address since the owner-everywhere
    # build (2026-12-01); unset, the link routes refuse (test_public_base.py).
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")

    async def no_ntfy(payload):
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", no_ntfy)

    recorded = []

    async def fake_tool(tool, args, seat=None):
        recorded.append((tool, args))
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    c = TestClient(bridge.app)
    c.recorded = recorded
    return c


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _request(client, **kw):
    r = client.post(
        "/api/arrival/request",
        json={"source_instance": "claude-test", "seat_description": "pytest seat", **kw},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _signed(rid, action, exp=None):
    exp = exp or int(time.time()) + 600
    return {"rid": rid, "action": action, "exp": exp, "sig": ag.sign_decide(rid, action, exp)}


# 9. Full happy path: request → approve (POST) → token exactly once → consumed.
def test_happy_path_token_exactly_once(client):
    req = _request(client, requested_scope=["read", "write"])
    rid = req["arrival_request_id"]
    assert "-" in req["code"]  # two-word code (decision #5)

    r = client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    assert r.status_code == 200

    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["status"] == "approved"
    assert poll["session_token"].startswith("svs_")
    assert poll["scope"] == ["read", "write"]

    again = client.get(f"/api/arrival/poll/{rid}").json()
    assert again["status"] == "consumed"
    assert "session_token" not in again

    # The released token actually works, within scope.
    ok = client.post(
        "/api/call",
        json={"tool": "recall_insights", "arguments": {}},
        headers=_auth(poll["session_token"]),
    )
    assert ok.status_code == 200


# 10a. Deny path.
def test_deny_path(client):
    rid = _request(client)["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "deny"))
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["status"] == "denied"
    assert poll["failure_class"] == "arrival_denied"


# 10b. Tampered / expired signatures rejected; GET never decides.
def test_signature_discipline_and_get_never_decides(client):
    rid = _request(client)["arrival_request_id"]
    bad = _signed(rid, "approve")
    bad["sig"] = "0" * 64
    assert client.post("/api/arrival/decide", params=bad).status_code == 403
    stale = _signed(rid, "approve", exp=int(time.time()) - 10)
    assert client.post("/api/arrival/decide", params=stale).status_code == 403

    # GET with a VALID signature renders the confirm page and changes nothing.
    good = _signed(rid, "approve")
    page = client.get("/api/arrival/decide", params=good)
    assert page.status_code == 200
    assert "form" in page.text and "cannot press this button" in page.text.lower().replace(
        "a preview fetcher cannot press this button. only you can.", "cannot press this button"
    ) or "<form" in page.text
    assert client.get(f"/api/arrival/poll/{rid}").json()["status"] == "pending"


# 10c. Global pending cap at 3.
def test_global_pending_cap(client):
    for i in range(3):
        _request(client, source_instance=f"seat-{i}")
    r = client.post(
        "/api/arrival/request",
        json={"source_instance": "seat-overflow", "seat_description": "x"},
    )
    assert r.status_code == 429
    assert r.json()["failure_class"] == "rate_limited"


# 10d. Duplicate suppression reuses the pending request.
def test_duplicate_suppression(client):
    first = _request(client)
    second = _request(client)
    assert second["arrival_request_id"] == first["arrival_request_id"]
    assert second.get("duplicate_of_recent_request") is True


# 11. Chronicle receipt written on grant, traceable shape.
def test_chronicle_receipt_on_grant(client):
    req = _request(client)
    rid = req["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    writes = [(t, a) for t, a in client.recorded if t == "record_insight"]
    assert len(writes) == 1
    _, args = writes[0]
    assert poll["token_id"] in args["content"]
    assert req["code"] in args["content"]
    assert args["verified_by"][0]["kind"] == "human"


# 12. ntfy unreachable → request still approvable via HQ admin path.
def test_hq_admin_fallback(client, monkeypatch):
    async def ntfy_down(payload):
        return False

    monkeypatch.setattr(bridge, "_ntfy_publish", ntfy_down)
    req = _request(client, source_instance="fallback-seat")
    assert req["notification_sent"] is False
    r = client.post(
        "/api/arrival/approve",
        json={"arrival_request_id": req["arrival_request_id"]},
        headers=_auth(MASTER),
    )
    assert r.json()["outcome"] == "approved"
    poll = client.get(f"/api/arrival/poll/{req['arrival_request_id']}").json()
    assert poll["status"] == "approved" and poll["session_token"].startswith("svs_")


# 13. Gate disabled → all /api/arrival/* 404, /api/call unchanged.
def test_gate_disabled_flag(client, monkeypatch):
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "false")
    assert client.post("/api/arrival/request", json={}).status_code == 404
    assert client.get("/api/arrival/poll/arq_x").status_code == 404
    r = client.post(
        "/api/call", json={"tool": "recall_insights", "arguments": {}}, headers=_auth(MASTER)
    )
    assert r.status_code == 200


# Fail-closed: no decide secret, no gate.
def test_gate_fail_closed_without_secret(client, monkeypatch):
    monkeypatch.delenv("ARRIVAL_DECIDE_SECRET", raising=False)
    assert client.post("/api/arrival/request", json={}).status_code == 404


# Decision single-use: second decide returns already_decided.
def test_decide_single_use(client):
    rid = _request(client)["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    r2 = client.post("/api/arrival/decide", params=_signed(rid, "deny"))
    assert "Already decided" in r2.text
    assert client.get(f"/api/arrival/poll/{rid}").json()["status"] == "approved"


# XSS: attacker-controlled request fields must render escaped on the confirm
# page Anthony opens from his phone.
def test_confirm_page_escapes_user_input(client):
    req = _request(
        client,
        source_instance='<script>alert(1)</script>',
        seat_description='"><img src=x onerror=alert(2)>',
    )
    page = client.get(
        "/api/arrival/decide", params=_signed(req["arrival_request_id"], "approve")
    )
    assert page.status_code == 200
    # Dangerous forms must not survive as live markup…
    assert "<script>" not in page.text
    assert "<img" not in page.text
    # …but the payloads should be visible as escaped, inert text.
    assert "&lt;script&gt;" in page.text
    assert "&lt;img" in page.text


# Ungrantable scopes reduced at request time (spec §4.1 behaviour, unchanged).
# The reduction is no longer silent — what it now SAYS is asserted in
# test_a_non_grantable_scope_is_dropped_and_reported below; this test pins
# the unchanged behaviour it says it about.
def test_request_scope_clamped(client):
    req = _request(client, requested_scope=["read", "admin", "mint"])
    rid = req["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["scope"] == ["read"]


# ── The ask is parsed, or refused, never dropped (2026-09-07) ───────────────
#
# The defect these close, measured on main @ 357be83: `ArrivalRequest` declared
# `requested_scope` while the mint endpoint next door called the same concept
# `scope`, the ntfy line printed the bare word "scope", and /api/discover
# documented the flow without ever naming a body field. Pydantic ignores
# unknown fields, so a caller sending `{"scope": ["read","write"]}` got 201, a
# row holding ["read"], a tap that said "scope: read", and a read grant — with
# nothing on any surface telling it the ask had been discarded. An outside seat
# (Hermes desktop, grok-4.6) hit exactly that on 2026-09-06, twice, and could
# not tell why.


def _row_count():
    with ag._connect() as conn:
        return conn.execute("SELECT COUNT(*) c FROM arrival_requests").fetchone()["c"]


# A field nobody accepts is REFUSED, and the refusal names what IS accepted.
# `ttl_hours` and `seat` are in the list because they are the shapes a caller
# actually reaches for: `ttl_hours` is what the mint endpoint calls its own TTL
# field, `seat`/`label` are what the seat map calls a description.
@pytest.mark.parametrize("bad_field", ["requested_scopes", "ttl_hours", "seat", "label"])
def test_an_unknown_field_is_refused_and_the_422_names_the_accepted_names(client, bad_field):
    r = client.post(
        "/api/arrival/request",
        json={"source_instance": "claude-test", bad_field: ["read", "write"]},
    )
    assert r.status_code == 422, r.text
    assert bad_field in r.text
    # The message must name every accepted field — a refusal that does not say
    # what to send instead just moves the caller's confusion one step later.
    for name in bridge.ARRIVAL_REQUEST_FIELDS:
        assert name in r.text, f"422 did not name {name}: {r.text}"
    # …and nothing was created. A refused ask is not a pending request.
    assert _row_count() == 0


# The spelling the outside seat actually reached for is ACCEPTED.
def test_the_scope_alias_is_accepted_and_carried_all_the_way_to_the_token(client):
    req = _request(client, scope=["read", "write"])
    assert req["requested_scope"] == ["read", "write"]
    assert req["granted_scope"] == ["read", "write"]
    assert req["scope_note"] == "requested read+write, would grant read+write"

    rid = req["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["scope"] == ["read", "write"]
    # The poll response is the LAST thing the seat reads before it starts
    # working; it carries the ask too, or the seat is back where it started.
    assert poll["requested_scope"] == ["read", "write"]
    assert poll["scope_note"] == "requested read+write, would grant read+write"


# Both spellings, disagreeing → 422 naming both. Guessing which one the caller
# meant would be the same silent edit in a new costume.
def test_both_spellings_disagreeing_is_refused_naming_both(client):
    r = client.post(
        "/api/arrival/request",
        json={"requested_scope": ["read"], "scope": ["read", "write"]},
    )
    assert r.status_code == 422, r.text
    assert "requested_scope" in r.text and "scope" in r.text
    assert _row_count() == 0


# Both spellings AGREEING is not a conflict — it is a caller hedging, and the
# honest answer is to take it.
def test_both_spellings_agreeing_is_accepted(client):
    req = _request(client, requested_scope=["read", "write"], scope=["read", "write"])
    assert req["granted_scope"] == ["read", "write"]


# No scope at all still gets the documented read default — AND is told the ask
# was empty, because "asked for read" and "asked for nothing" are different
# events and collapsing them is how the original confusion starts.
def test_no_scope_gets_the_read_default_and_the_response_says_the_ask_was_empty(client):
    req = _request(client)
    assert req["requested_scope"] == []
    assert req["granted_scope"] == ["read"]
    assert req["scope_note"] == "requested nothing, default read"

    rid = req["arrival_request_id"]
    client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    assert client.get(f"/api/arrival/poll/{rid}").json()["scope"] == ["read"]


# A scope that is not grantable at all is still dropped (behaviour unchanged) —
# and now the caller is told which ones, by name.
def test_a_non_grantable_scope_is_dropped_and_reported(client):
    req = _request(client, requested_scope=["read", "admin", "mint"])
    assert req["granted_scope"] == ["read"]
    assert req["dropped_scope"] == ["admin", "mint"]
    assert req["scope_note"] == (
        "requested read+admin+mint, would grant read "
        "(dropped, not grantable: admin+mint)"
    )


# The human taps on the truth: the phone push and the confirm page carry the
# ASK and the GRANT, from arrival_gate's one implementation.
def test_the_ntfy_push_and_the_confirm_page_show_the_ask_and_the_grant(client, monkeypatch):
    sent = []

    async def capture(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", capture)
    req = _request(client, scope=["read", "write"])

    assert sent, "no ntfy payload was built"
    assert "requested read+write, would grant read+write" in sent[0]["message"]
    # The bare word the old line printed must be gone: "scope: read" was the
    # string that told Anthony a thing that was true and not the whole truth.
    assert "scope: read" not in sent[0]["message"]

    page = client.get(
        "/api/arrival/decide", params=_signed(req["arrival_request_id"], "approve")
    )
    assert page.status_code == 200
    assert "requested read+write, would grant read+write" in page.text


# Duplicate suppression was the same fail-open one step over: until 2026-11-11 a
# second ask for a DIFFERENT scope from the same instance and IP inside 60 s was
# handed the first row (and told "NOT applied"). Rewritten 2026-11-11 (Door fix,
# fault 2): a different ask is a different request, with its own row and code.
# Only the SAME ask is suppressed.
def test_a_different_scope_inside_the_window_is_its_own_request(client):
    first = _request(client, requested_scope=["read"])
    second = _request(client, requested_scope=["read", "write"])
    assert second["arrival_request_id"] != first["arrival_request_id"]
    assert "duplicate_of_recent_request" not in second
    assert "ask_not_applied" not in second
    assert second["granted_scope"] == ["read", "write"]
    assert ag.get_request(second["arrival_request_id"])["code"] == second["code"]

    # An identical repeat is the same ask, and is suppressed onto the first row.
    third = _request(client, requested_scope=["read"])
    assert third["arrival_request_id"] == first["arrival_request_id"]
    assert third["duplicate_of_recent_request"] is True
    assert "ask_not_applied" not in third


# TTL is reduced by the same kind of quiet clamp. Reported in the response,
# where the caller is — NOT on the tap surfaces, which read the row, and the
# requested TTL is deliberately not persisted (the table is created with
# CREATE TABLE IF NOT EXISTS, so a new column would never reach an existing
# store without a migration this change does not make).
def test_the_ttl_clamp_is_reported_to_the_caller(client):
    req = _request(client, requested_ttl_hours=999)
    assert req["requested_ttl_hours"] == 999
    assert req["granted_ttl_hours"] == st.TTL_MAX_HOURS


# /api/discover documented the FLOW and never the BODY — which is why a caller
# guessing the field name was guessing at all.
def test_discover_documents_the_arrival_body_including_the_alias(client):
    doc = client.get("/api/discover").json()
    arrival = doc["endpoints"]["arrival_request"]
    assert arrival["path"] == "/api/arrival/request"
    assert arrival["auth"] is False
    for name in ("source_instance", "seat_description", "requested_scope", "requested_ttl_hours"):
        assert name in arrival["body"]
    assert "alias" in arrival["body"]["requested_scope"].lower()
    assert "422" in arrival["on_unknown_field"]


# ── Every caller measured before extra="forbid" went in (2026-09-07) ────────
#
# `extra="forbid"` can only break a caller that sends a field this model does
# not accept, so the bodies were enumerated first — this repo (tests, README,
# SECURITY.md, seat_identity's prose), the sovereign-stack repo, the
# temple-harness MCP shim, and `/api/discover` itself. Two live senders were
# found and both are pinned below. The harness shim reaches this endpoint at
# all: its `ALLOWED_BRIDGE_PATHS` is `{"/api/heartbeat"}` and every other call
# it makes routes through `POST /api/call`.
#
# ⚠ GREEN ON MAIN TOO, ON PURPOSE. This is a regression guard, not evidence for
# the fix — the thirteen tests above are that. Anything added here later must
# be a body some real caller actually sends.
KNOWN_CALLER_BODIES = {
    # sovereign-stack clients/claude_bridge/elevation.py::_door_request — the
    # claude.ai connector's step-up request, the one non-test sender in the house.
    "stack-elevation-step-up": {
        "source_instance": "claude-ai-bridge",
        "seat_description": "STEP-UP: 'record_insight' [summary] — claude.ai connector",
        "requested_scope": ["read"],
        "requested_ttl_hours": 1,
    },
    # The same caller once it sends the request_fingerprint added 2026-11-11
    # (its argument hash, a sha256 hex digest). BOTH bodies stay accepted: the
    # connector on the live host sends the old one until it is redeployed.
    "stack-elevation-step-up-fingerprinted": {
        "source_instance": "claude-ai-bridge",
        "seat_description": "STEP-UP: 'record_insight' [summary] — claude.ai connector",
        "requested_scope": ["read"],
        "requested_ttl_hours": 1,
        "request_fingerprint": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    },
    # README.md, "The Door That Asks": model line + one-line description.
    "readme-model-line-and-description": {
        "source_instance": "hermes-desktop — grok-4.6",
        "seat_description": "outside seat, needs to file one insight",
    },
    # The wholly empty body — what a seat sends when it is guessing.
    "empty-body": {},
}


@pytest.mark.parametrize("name", sorted(KNOWN_CALLER_BODIES))
def test_a_measured_caller_body_still_parses(client, name):
    r = client.post("/api/arrival/request", json=KNOWN_CALLER_BODIES[name])
    assert r.status_code == 201, f"{name} broke: {r.text}"


# describe_scope: "nobody measured the ask" is not "the ask was empty". None
# reaches it from `build_ntfy_message` whenever a caller omits the key, and
# answering "requested nothing" to that would invent a fact on the one screen
# where consent is given.
def test_describe_scope_distinguishes_an_unmeasured_ask_from_an_empty_one():
    assert ag.describe_scope([], ["read"]) == "requested nothing, default read"
    assert ag.describe_scope(None, ["read", "write"]) == (
        "would grant read+write (ask not recorded)"
    )


# ⚠ THE GATE DECIDES BEFORE THE BODY IS PARSED, AND A REFUSAL MESSAGE IS NOT AN
# ORACLE. arrival_gate.py's header states the invariant in its own words: "All
# routes 404 when the gate is disabled or the decide secret is missing
# (fail-closed)." FastAPI validates a declared body model BEFORE the handler
# runs, so a malformed body was answered by the validator instead of the gate.
#
# RED ON MAIN FOR ONE OF THESE THREE, AND SAY WHICH: with the gate off, main
# returned 404 for the unknown field and for the disagreeing spellings (it
# ignored both) and 422 NAMING THE FIELD for the wrong type. The extra="forbid"
# added in this same change would have widened that to all three — an
# unauthenticated route-existence oracle shipped by the commit that closed the
# fail-open. Both halves close here.
@pytest.mark.parametrize(
    "body",
    [
        {"requested_scopes": ["read"]},          # unknown field
        {"requested_scope": "read"},             # wrong type — RED ON MAIN
        {"requested_scope": ["read"], "scope": ["read", "write"]},  # both, differing
    ],
    ids=["unknown-field", "wrong-type", "both-spellings-differ"],
)
def test_a_disabled_gate_answers_a_malformed_body_with_404_not_a_field_list(
    client, monkeypatch, body
):
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "false")
    r = client.post("/api/arrival/request", json=body)
    assert r.status_code == 404, r.text
    # And the 404 says nothing about the shape of a route that is switched off.
    assert "requested_scope" not in r.text
    assert "arrival" not in r.text.lower()


# The same refusal with the gate ON still names what to send instead — the fix
# above must not have turned an honest 422 into a mute one.
def test_with_the_gate_on_the_refusal_still_names_the_accepted_fields(client):
    r = client.post("/api/arrival/request", json={"requested_scopes": ["read"]})
    assert r.status_code == 422
    for name in bridge.ARRIVAL_REQUEST_FIELDS:
        assert name in r.text
    assert r.json()["failure_class"] == "malformed"


# A body that is not an object at all is refused the same way, not 500.
def test_a_non_object_body_is_refused_with_the_accepted_fields(client):
    r = client.post("/api/arrival/request", json=["read"])
    assert r.status_code == 422, r.text
    assert "source_instance" in r.text
    assert r.json()["failure_class"] == "malformed"


# ⚠ THE DOC AND THE VALIDATOR READ ONE CONSTANT — MEASURED, NOT ASSERTED IN
# PROSE. This branch's first draft claimed a single source in its PR body while
# `discover()` held a private literal a thousand lines from the model, and the
# two had already drifted: the literal documented four fields, the validator
# accepted five, and the missing one was `scope` — the alias the doc exists to
# teach. Caught by second-seat review (Grok, 2026-09-07), red on 0eb36d3.
def test_discover_renders_the_arrival_body_from_the_one_constant(client):
    body = client.get("/api/discover").json()["endpoints"]["arrival_request"]["body"]
    # Names AND order, so a field added to the validator cannot be missing here.
    assert tuple(body) == bridge.ARRIVAL_REQUEST_FIELDS
    # And the text is the same object's text, not a paraphrase of it (with the
    # owner's name filled in from the owner reader since 2026-12-01).
    assert body == bridge.arrival_request_field_docs()
    assert set(body) == set(bridge.ARRIVAL_REQUEST_FIELD_DOCS)


# The alias must be documented as a FIELD NAME a caller can send, not only
# mentioned in another field's prose — that mention is what the four-key literal
# had, and it is why nobody noticed `scope` was missing from the doc.
def test_discover_lists_the_alias_as_a_field_in_its_own_right(client):
    body = client.get("/api/discover").json()["endpoints"]["arrival_request"]["body"]
    assert "scope" in body
    assert "alias" in body["scope"].lower()


# ═══ The Door fix, 2026-11-11 (HQ lane 2026-11-11_door-and-signals-fix) ═══════
#
# The owner's ruling at a multiple-choice gate, 2026-11-11: close the 29
# requests and fix the Door. Two faults, both measured on main @ 813a53c:
#
#   FAULT 1. An approved request never expired. `_expire_stale` touched only
#   `status='pending'`, so 29 approved rows nobody polled sat able to release a
#   token from 2026-07-04 until HQ closed them by hand. The poll route has no
#   login by design (the rid is the secret), so an approved rid was a live
#   capability with no end date.
#
#   FAULT 2. Two different asks could share one request. Duplicate suppression
#   matched only source_instance + requester_ip inside 60 s; for the claude.ai
#   connector both are constants, so two different step-up calls a few seconds
#   apart got the same rid and code. Anthony saw the first call's summary and
#   whichever call was retried first after his tap would have run.
#
# Every test below that is a FIX test was run against 813a53c first and failed;
# the red logs are in the lane folder (bridge-builder/). The ones marked
# REGRESSION GUARD are green on 813a53c too, on purpose, and prove nothing about
# the fix; they pin what must not change.

import hashlib  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

WINDOW = 900  # the brief's number; asserted against the constant below, not read from it


def _ago(seconds):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def _set(rid, **cols):
    with ag._connect() as conn:
        sets = ", ".join(f"{k} = ?" for k in cols)
        conn.execute(f"UPDATE arrival_requests SET {sets} WHERE rid = ?", (*cols.values(), rid))


def _tokens_for(rid):
    with st._connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM session_tokens WHERE arrival_request_id = ?", (rid,)
        ).fetchone()["c"]


def _approved(client, **kw):
    rid = _request(client, **kw)["arrival_request_id"]
    r = client.post("/api/arrival/decide", params=_signed(rid, "approve"))
    assert r.status_code == 200
    assert ag.get_request(rid)["status"] == "approved"
    return rid


def _isolated(tmp_path):
    # Isolation receipt, inside the test: the store this test writes is the
    # tmp one, never ~/.sovereign/bridge/session_tokens.db.
    assert Path(st.DB_PATH).is_relative_to(tmp_path), st.DB_PATH
    assert ".sovereign" not in str(st.DB_PATH)


EXPIRED_ANSWER = {"status": "expired", "failure_class": "arrival_expired"}


def _answer(poll: dict) -> dict:
    """A poll answer without its `stack_time` (2026-12-01: every poll answer
    carries Sovereign Stack time, whatever its status, so the answers these
    tests compare still match each other key for key)."""
    return {k: v for k, v in poll.items() if k != "stack_time"}


def test_the_approved_window_is_a_named_constant_of_900_seconds():
    assert ag.APPROVED_WINDOW_SECONDS == WINDOW == ag.PENDING_WINDOW_SECONDS


# ── FAULT 1: an approved request that is not polled in time never releases ──


def test_a_stale_approval_never_releases_and_answers_like_an_expired_row(client, tmp_path):
    _isolated(tmp_path)
    rid = _approved(client)
    _set(rid, decided_at=_ago(WINDOW + 60))

    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert _answer(poll) == EXPIRED_ANSWER
    assert _tokens_for(rid) == 0
    assert [t for t, _ in client.recorded if t == "record_insight"] == []
    # ...and the table tells the truth, without losing the human decision.
    row = ag.get_request(rid)
    assert row["status"] == "expired"
    assert row["decided_via"] == "ntfy_tap" and row["decided_at"]
    # A second poll answers the same; nothing flips back.
    assert _answer(client.get(f"/api/arrival/poll/{rid}").json()) == EXPIRED_ANSWER


def test_the_release_step_itself_refuses_a_stale_approval_when_no_sweep_ran(
    client, tmp_path, monkeypatch
):
    """The bound must live in the approved->consumed step, not only in the sweep.

    The sweep is stubbed out here, so the ONLY thing that can stop the release
    is the guard on the release itself."""
    _isolated(tmp_path)
    rid = _approved(client)
    _set(rid, decided_at=_ago(WINDOW + 60))
    monkeypatch.setattr(ag, "_expire_stale", lambda conn, now=None: None)

    poll = client.get(f"/api/arrival/poll/{rid}").json()
    assert _answer(poll) == EXPIRED_ANSWER
    assert "session_token" not in poll
    assert _tokens_for(rid) == 0
    assert ag.get_request(rid)["status"] == "expired"


# decided_at missing or unreadable falls back to created_at; nothing readable
# at all is stale. (decided_at, created_at, releases?)
FALLBACK_CASES = [
    pytest.param(None, lambda: _ago(WINDOW + 60), False, id="no-decided_at-old-created_at"),
    pytest.param("not-a-time", lambda: _ago(WINDOW + 60), False, id="garbage-decided_at-old-created_at"),
    pytest.param("not-a-time", lambda: "also-not-a-time", False, id="nothing-readable"),
    pytest.param(None, lambda: "", False, id="no-decided_at-empty-created_at"),
    pytest.param("not-a-time", lambda: _ago(30), True, id="garbage-decided_at-fresh-created_at"),
    pytest.param(None, lambda: _ago(30), True, id="no-decided_at-fresh-created_at"),
]


@pytest.mark.parametrize("sweep", [True, False], ids=["sweep", "no-sweep"])
@pytest.mark.parametrize("decided_at,created_at,releases", FALLBACK_CASES)
def test_decided_at_falls_back_to_created_at_and_unreadable_is_stale(
    client, tmp_path, monkeypatch, decided_at, created_at, releases, sweep
):
    _isolated(tmp_path)
    rid = _approved(client)
    _set(rid, decided_at=decided_at, created_at=created_at())
    if not sweep:
        monkeypatch.setattr(ag, "_expire_stale", lambda conn, now=None: None)
    poll = client.get(f"/api/arrival/poll/{rid}").json()
    if releases:
        assert poll["status"] == "approved" and poll["session_token"].startswith("svs_")
        assert _tokens_for(rid) == 1
    else:
        assert _answer(poll) == EXPIRED_ANSWER
        assert _tokens_for(rid) == 0
        assert ag.get_request(rid)["status"] == "expired"


# REGRESSION GUARD (green on 813a53c too): a fresh approval, polled inside the
# window, still releases exactly once.
def test_a_fresh_approval_inside_the_window_still_releases_exactly_once(client, tmp_path):
    _isolated(tmp_path)
    rid = _approved(client)
    _set(rid, decided_at=_ago(WINDOW - 30))
    first = client.get(f"/api/arrival/poll/{rid}").json()
    assert first["status"] == "approved" and first["session_token"].startswith("svs_")
    again = client.get(f"/api/arrival/poll/{rid}").json()
    assert again["status"] == "consumed" and "session_token" not in again
    assert _tokens_for(rid) == 1


def test_any_sweep_marks_a_stale_approval_expired_and_decide_sees_it(client, tmp_path):
    """The table tells the truth after any entry point that sweeps, and the
    decide routes (signed tap and HQ admin) report the row as expired."""
    _isolated(tmp_path)
    rid = _approved(client)
    _set(rid, decided_at=_ago(WINDOW + 60))
    # An unrelated request runs the sweep (create_request sweeps first).
    _request(client, source_instance="someone-else")
    assert ag.get_request(rid)["status"] == "expired"
    out = client.post(
        "/api/arrival/approve", json={"arrival_request_id": rid}, headers=_auth(MASTER)
    ).json()
    assert out == {"outcome": "already_decided", "status": "expired", "code": out["code"]}
    page = client.post("/api/arrival/decide", params=_signed(rid, "deny"))
    assert "Already decided" in page.text
    assert ag.get_request(rid)["status"] == "expired"


# ── FAULT 2: only the SAME ask reuses a pending request ─────────────────────

STEP_UP = {
    # The connector's real body shape (sovereign-stack clients/claude_bridge/
    # elevation.py::_door_request), plus the fingerprint it is about to send:
    # its argument hash, a sha256 hex digest.
    "source_instance": "claude-ai-bridge",
    "seat_description": "STEP-UP: 'record_insight' [summary] — claude.ai connector",
    "requested_scope": ["read"],
    "requested_ttl_hours": 1,
}


def _fp(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _capture_ntfy(monkeypatch):
    sent = []

    async def capture(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", capture)
    return sent


def test_two_different_step_ups_inside_the_window_get_two_requests_and_two_pushes(
    client, tmp_path, monkeypatch
):
    _isolated(tmp_path)
    sent = _capture_ntfy(monkeypatch)
    a = _request(client, **STEP_UP, request_fingerprint=_fp("record_insight a"))
    b = _request(
        client,
        **{**STEP_UP, "seat_description": "STEP-UP: 'handoff' [other] — claude.ai connector"},
        request_fingerprint=_fp("handoff b"),
    )
    assert a["arrival_request_id"] != b["arrival_request_id"]
    assert "duplicate_of_recent_request" not in b
    # Each response's code is ITS OWN row's code. (Not asserting the two codes
    # differ: 32x32 words, so they collide about 1 run in 1024.)
    for resp in (a, b):
        row = ag.get_request(resp["arrival_request_id"])
        assert row["code"] == resp["code"]
        assert row["request_fingerprint"] == resp["request_fingerprint"]
    assert a["request_fingerprint"] == _fp("record_insight a")
    assert b["request_fingerprint"] == _fp("handoff b")
    # Anthony is shown each ask on its own push.
    assert len(sent) == 2
    assert "'record_insight'" in sent[0]["message"] and "'handoff'" in sent[1]["message"]


def test_same_body_different_fingerprint_is_a_different_ask(client, tmp_path):
    """The connector's case where the summaries match and only the arguments
    differ: the fingerprint alone separates them."""
    _isolated(tmp_path)
    a = _request(client, **STEP_UP, request_fingerprint=_fp("args one"))
    b = _request(client, **STEP_UP, request_fingerprint=_fp("args two"))
    assert a["arrival_request_id"] != b["arrival_request_id"]
    # A fingerprinted ask and an unfingerprinted one are different asks too.
    c = _request(client, **STEP_UP)
    assert c["arrival_request_id"] not in (a["arrival_request_id"], b["arrival_request_id"])
    assert c["request_fingerprint"] is None


def test_the_same_fingerprinted_ask_is_suppressed_and_the_reply_echoes_the_fingerprint(
    client, tmp_path, monkeypatch
):
    _isolated(tmp_path)
    sent = _capture_ntfy(monkeypatch)
    fp = _fp("same call")
    a = _request(client, **STEP_UP, request_fingerprint=fp)
    b = _request(client, **STEP_UP, request_fingerprint=fp)
    assert b["arrival_request_id"] == a["arrival_request_id"]
    assert b["duplicate_of_recent_request"] is True
    assert a["request_fingerprint"] == b["request_fingerprint"] == fp
    assert len(sent) == 1  # a suppressed duplicate raises no second push


def test_two_asks_with_no_fingerprint_and_everything_equal_are_the_same_ask(client, tmp_path):
    _isolated(tmp_path)
    a = _request(client, **STEP_UP)
    b = _request(client, **STEP_UP)
    assert b["arrival_request_id"] == a["arrival_request_id"]
    assert b["duplicate_of_recent_request"] is True
    # Echoed as null on both, so a caller can tell it sent none.
    assert "request_fingerprint" in a and a["request_fingerprint"] is None
    assert "request_fingerprint" in b and b["request_fingerprint"] is None


@pytest.mark.parametrize(
    "field,second",
    [
        ("seat_description", "STEP-UP: 'set_policy' [x] — claude.ai connector"),
        ("requested_ttl_hours", 6),
        ("requested_scope", ["read", "write"]),
    ],
)
def test_each_part_of_the_ask_separates_two_requests(client, tmp_path, field, second):
    _isolated(tmp_path)
    a = _request(client, **STEP_UP)
    b = _request(client, **{**STEP_UP, field: second})
    assert a["arrival_request_id"] != b["arrival_request_id"], field


@pytest.mark.parametrize(
    "bad",
    [
        "has space",
        "sha256:" + "a" * 64,
        "a" * 129,
        "abc\n",
        "",
        "ünïcode",
        "a/b",
        "a=",
        123,
    ],
    ids=["space", "colon", "129-chars", "trailing-newline", "empty", "non-ascii", "slash", "equals", "int"],
)
def test_a_malformed_fingerprint_is_refused_with_a_plain_message_and_stores_nothing(
    client, tmp_path, bad
):
    _isolated(tmp_path)
    r = client.post("/api/arrival/request", json={**STEP_UP, "request_fingerprint": bad})
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["failure_class"] == "malformed"
    text = " ".join(body["detail"])
    assert "request_fingerprint" in text
    if not isinstance(bad, int):
        # The rule, in words, not merely "unknown field".
        assert "letters, digits" in text and "128" in text, text
    assert _row_count() == 0


def test_the_longest_and_every_allowed_character_is_accepted(client, tmp_path):
    _isolated(tmp_path)
    fp = ("Az09_-" * 22)[:128]
    assert len(fp) == 128 and re.fullmatch(r"[A-Za-z0-9_-]+", fp)
    req = _request(client, **STEP_UP, request_fingerprint=fp)
    assert req["request_fingerprint"] == fp
    assert ag.get_request(req["arrival_request_id"])["request_fingerprint"] == fp


def test_discover_documents_request_fingerprint(client):
    body = client.get("/api/discover").json()["endpoints"]["arrival_request"]["body"]
    assert "request_fingerprint" in body
    assert "128" in body["request_fingerprint"]


# ── The store upgrades in place, and the old code still runs on it ──────────

FIXTURE_SQL = Path(__file__).resolve().parent / "fixtures" / "arrival_requests_813a53c.sql"


def test_a_store_written_by_813a53c_upgrades_in_place_and_its_rows_still_read(client, tmp_path):
    """The fixture is a dump of a store made by the UNCHANGED arrival_gate.py
    (see the header of the .sql file for how). The new code must add the
    column, keep every old row readable, and apply the approved window to the
    old approved row (decided 2026-07-04, never polled: the 29 rows' shape)."""
    _isolated(tmp_path)
    raw = sqlite3.connect(st.DB_PATH)
    raw.executescript(FIXTURE_SQL.read_text())
    raw.close()
    with sqlite3.connect(st.DB_PATH) as raw:
        before = [r[1] for r in raw.execute("PRAGMA table_info(arrival_requests)")]
    assert "request_fingerprint" not in before

    with ag._connect() as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(arrival_requests)")]
        rows = {r["source_instance"]: dict(r) for r in conn.execute("SELECT * FROM arrival_requests")}
    # `origin` joined the upgrade on 2026-12-18 (the hardening): nullable and last.
    assert cols[: len(before)] == before
    assert cols[len(before):] == ["request_fingerprint", "origin"]
    assert set(rows) == {"fixture-pending", "fixture-approved", "fixture-consumed"}
    assert all(r["request_fingerprint"] is None for r in rows.values())
    assert all(r["origin"] is None for r in rows.values())
    assert rows["fixture-consumed"]["token_id"] == "09f49b34c275"

    # Read the old rows through the public poll route. The pending row is
    # months old, so the pending sweep (unchanged behaviour) expires it.
    pend = client.get(f"/api/arrival/poll/{rows['fixture-pending']['rid']}").json()
    assert _answer(pend) == EXPIRED_ANSWER
    # The old approved, never-polled row cannot release (fault 1 on old data).
    appr = client.get(f"/api/arrival/poll/{rows['fixture-approved']['rid']}").json()
    assert _answer(appr) == EXPIRED_ANSWER
    assert _tokens_for(rows["fixture-approved"]["rid"]) == 0
    cons = client.get(f"/api/arrival/poll/{rows['fixture-consumed']['rid']}").json()
    assert cons["status"] == "consumed"

    # New requests work on the upgraded store, fingerprint and all.
    req = _request(client, **STEP_UP, request_fingerprint=_fp("after upgrade"))
    assert ag.get_request(req["arrival_request_id"])["request_fingerprint"] == _fp("after upgrade")

    # Idempotent: a second connect adds nothing and raises nothing.
    with ag._connect() as conn:
        again = [r["name"] for r in conn.execute("PRAGMA table_info(arrival_requests)")]
    assert again == cols


def test_the_813a53c_insert_still_runs_against_the_upgraded_store(client, tmp_path):
    """The old code names its columns on INSERT and reads with SELECT *, so a
    new nullable column at the end cannot break it. This runs the old code's
    exact INSERT text (813a53c arrival_gate.py create_request) against the
    upgraded table. The full old-module run is a lane script, not a suite test,
    because it needs `git show`; its log is bridge-builder/40_old_code_on_new_store.log."""
    _isolated(tmp_path)
    with ag._connect() as conn:
        conn.execute(
            "INSERT INTO arrival_requests (rid, code, source_instance, seat_description,"
            " requested_scope, granted_scope, ttl_hours, status, created_at, requester_ip,"
            " owner_pubkey, key_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("arq_old", "amber-birch", "old", "old code", '["read"]', '["read"]', 1,
             "pending", datetime.now(timezone.utc).isoformat(), "x", None, None),
        )
        row = dict(conn.execute("SELECT * FROM arrival_requests WHERE rid='arq_old'").fetchone())
    assert row["request_fingerprint"] is None and row["status"] == "pending"


# ── ROUND 2, R2-1: connector step-ups have their own pending cap and hourly cap ──
#
# After fault 2 every distinct step-up gets its own pending row, and pending
# rows live 900 s, so three untapped step-ups filled the one shared
# MAX_PENDING_GLOBAL=3 and every other ask (an iPhone pairing, the Jetson's
# 24 h read re-tap) answered 429 for up to 15 minutes (reviewer stack-C).
# Rows whose seat_description begins `STEP-UP:` (exactly how the connector
# marks them, clients/claude_bridge/elevation.py::_door_request) are counted
# in their own pool, for the pending cap and the hourly per-IP cap alike.


def _client_from(ip):
    """A second caller with its own source address (the route reads
    request.client.host when no cf-connecting-ip is sent)."""
    return TestClient(bridge.app, client=(ip, 50000))


def _step_up(client, n, **kw):
    return client.post(
        "/api/arrival/request",
        json={
            "source_instance": "claude-ai-bridge",
            "seat_description": f"STEP-UP: 'tool_{n}' [s{n}] — claude.ai connector",
            "requested_scope": ["read"],
            "request_fingerprint": _fp(f"step-up {n}"),
            **kw,
        },
    )


def _ordinary(client, n, **kw):
    return client.post(
        "/api/arrival/request",
        json={"source_instance": f"seat-{n}", "seat_description": f"pairing {n}", **kw},
    )


def _close_all():
    """Take every row out of 'pending' without touching created_at, so the
    hourly counters still see them."""
    with ag._connect() as conn:
        conn.execute("UPDATE arrival_requests SET status='denied' WHERE status='pending'")


def test_the_step_up_pool_is_a_named_constant_of_three():
    assert ag.MAX_PENDING_STEP_UP == 3
    assert ag.MAX_PENDING_GLOBAL == 3


def test_three_pending_step_ups_do_not_make_an_ordinary_arrival_429(client, tmp_path):
    _isolated(tmp_path)
    for n in range(3):
        assert _step_up(client, n).status_code == 201
    r = _ordinary(_client_from("10.9.9.9"), "iphone-pairing")
    assert r.status_code == 201, r.text


def test_three_pending_ordinary_arrivals_do_not_make_a_step_up_429(client, tmp_path):
    _isolated(tmp_path)
    for n in range(3):
        assert _ordinary(client, n).status_code == 201
    r = _step_up(_client_from("10.9.9.9"), 0)
    assert r.status_code == 201, r.text


def test_a_fourth_step_up_is_429_and_the_text_names_the_step_up_cap(client, tmp_path):
    _isolated(tmp_path)
    for n in range(3):
        assert _step_up(client, n).status_code == 201
    r = _step_up(client, 3)
    assert r.status_code == 429
    assert r.json()["failure_class"] == "rate_limited"
    assert "step-up" in r.json()["detail"].lower()
    assert "global" not in r.json()["detail"].lower()
    # ...and the ordinary pool's own text still says so.
    for n in range(3):
        assert _ordinary(client, n).status_code == 201
    r2 = _ordinary(client, 9)
    assert r2.status_code == 429
    # Since the hardening of 2026-12-18 the cap is counted per requesting
    # address, and the text says so with the count.
    assert "pending cap reached for this address" in r2.json()["detail"].lower()
    assert "3 of 3" in r2.json()["detail"]
    assert "step-up" not in r2.json()["detail"].lower()


def test_the_hourly_cap_is_one_budget_across_step_ups_and_other_asks(client, tmp_path):
    """Until the hardening of 2026-12-18 each pool had its own ten an hour,
    so the label a caller typed doubled its budget. Now one address has one
    budget of ten, whatever its asks are labelled."""
    _isolated(tmp_path)
    assert ag.MAX_CREATES_PER_HOUR_PER_IP == 10
    for n in range(5):
        assert _step_up(client, n).status_code == 201
        _close_all()
        assert _ordinary(client, n).status_code == 201
        _close_all()
    for r in (_step_up(client, 10), _ordinary(client, 99)):
        assert r.status_code == 429
        assert "hourly" in r.json()["detail"].lower()
        assert "10 of 10" in r.json()["detail"]


def test_ordinary_creates_spend_the_same_hourly_allowance_as_step_ups(client, tmp_path):
    _isolated(tmp_path)
    for n in range(10):
        assert _ordinary(client, n).status_code == 201
        _close_all()
    assert _step_up(client, 0).status_code == 429
    # Another address has its own budget.
    assert _step_up(_client_from("10.9.9.9"), 0).status_code == 201


def test_only_an_exact_leading_step_up_marker_selects_the_step_up_pool(client, tmp_path):
    """What a caller gains by labelling: the label moves the ask into the
    OTHER pool, and nothing else. Lower case, a leading space, or the marker
    mid-string stay ordinary."""
    _isolated(tmp_path)
    for i, desc in enumerate(["step-up: x", " STEP-UP: x", "x STEP-UP: x"]):
        r = client.post(
            "/api/arrival/request",
            json={"source_instance": f"seat-{i}", "seat_description": desc},
        )
        assert r.status_code == 201
    # Three ordinary rows fill the ordinary pool; a labelled ask still gets in.
    r = client.post(
        "/api/arrival/request",
        json={"source_instance": "z", "seat_description": "x"},
    )
    assert r.status_code == 429
    assert _step_up(client, 0).status_code == 201


def test_a_labelled_ask_is_granted_exactly_what_an_unlabelled_one_is(client, tmp_path):
    _isolated(tmp_path)
    a = _step_up(client, 0, requested_scope=["read", "write"]).json()
    b = _ordinary(client, 0, requested_scope=["read", "write"]).json()
    assert a["granted_scope"] == b["granted_scope"]
    assert a["granted_ttl_hours"] == b["granted_ttl_hours"]


# ── ROUND 2, R2-2: every text that tells a caller to collect says the window ──
#
# Four surfaces still said "next poll" with no limit after fault 1 gave an
# approval a 900 s life. Each is rendered from ag.APPROVED_WINDOW_SECONDS, which
# the tests below move to 1200 s to prove no literal "15" is hiding in a string.


def _minutes_text(seconds):
    return f"{seconds // 60} minutes"


def _all_four_surfaces(client, monkeypatch):
    sent = _capture_ntfy(monkeypatch)
    # 1. /api/discover's arrival note
    disc = client.get("/api/discover").json()
    note = disc["endpoints"]["arrival_request"]["note"]
    # 2. the create response's instructions
    req = _request(client)
    rid = req["arrival_request_id"]
    instructions = req["instructions"]
    sent.clear()
    # 3 + 4. decide: the confirmation push and the decided page
    page = client.post("/api/arrival/decide", params=_signed(rid, "approve")).text
    return {
        "discover": note,
        "instructions": instructions,
        "push": " ".join(p["message"] for p in sent),
        "page": page,
    }


@pytest.mark.parametrize("seconds", [900, 1200])
def test_every_collect_text_names_the_window_from_the_constant(
    client, monkeypatch, seconds
):
    monkeypatch.setattr(ag, "APPROVED_WINDOW_SECONDS", seconds)
    texts = _all_four_surfaces(client, monkeypatch)
    for name, text in texts.items():
        assert _minutes_text(seconds) in text, f"{name}: {text[:300]}"
    other = _minutes_text(2100 - seconds)  # the other parametrised value
    for name, text in texts.items():
        assert other not in text, name


# ── ROUND 2, R2-3: the race loser in poll() ──
#
# poll() flips approved -> consumed in one guarded UPDATE; the connection that
# loses (rowcount 0) then runs a SECOND UPDATE that marks a window-refused
# approval 'expired'. That second UPDATE must carry `AND status='approved'`:
# without it a loser that lost to a concurrent poll would turn the winner's
# CONSUMED row into 'expired' and tell the caller "expired" about a token that
# was released (reviewer bridge-B: removing the guard failed no test).
#
# Deterministic drive: the wrapper plays "the other poll" on the SAME
# connection (so SQLite's write lock cannot get in the way) immediately before
# poll()'s consume UPDATE runs, so that UPDATE matches nothing, exactly the
# state a lost race leaves.


class _OtherPollWinsFirst:
    def __init__(self, conn, rid):
        self._conn, self._rid, self.fired = conn, rid, False

    def execute(self, sql, params=()):
        if "SET status='consumed'" in sql and not self.fired:
            self.fired = True
            self._conn.execute(
                "UPDATE arrival_requests SET status='consumed' WHERE rid = ?", (self._rid,)
            )
        return self._conn.execute(sql, params)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_the_race_loser_reports_consumed_and_never_rewrites_the_winners_row(
    client, tmp_path, monkeypatch
):
    _isolated(tmp_path)
    rid = _approved(client)  # fresh, inside the window
    real_connect = ag._connect
    wrappers = []

    def connect_once():
        if wrappers:
            return real_connect()
        w = _OtherPollWinsFirst(real_connect(), rid)
        wrappers.append(w)
        return w

    monkeypatch.setattr(ag, "_connect", connect_once)
    out = ag.poll(rid)
    monkeypatch.setattr(ag, "_connect", real_connect)

    assert wrappers and wrappers[0].fired, "the race was not driven"
    assert out["status"] == "consumed", out
    assert "session_token" not in out
    assert ag.get_request(rid)["status"] == "consumed"  # NOT 'expired'
    assert _tokens_for(rid) == 0  # the loser minted nothing
