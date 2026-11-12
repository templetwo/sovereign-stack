"""Tests for the Claude connector's step-up elevation module (feat/claude-connector).

Covers the Door That Asks client in clients/claude_bridge/elevation.py:
fail-closed unavailability, the request -> pending -> poll -> active/denied
lifecycle, poll throttling, TTL expiry, and the plaintext-once invariant
(the svs_ session token minted at approval is a receipt and must never be
persisted anywhere by this module).

Hermetic: all module-level storage Paths are monkeypatched into tmp_path,
and elevation's httpx usage is replaced by a fake AsyncClient — no network,
nothing under ~/.sovereign is touched.
"""

import asyncio
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

_CLIENTS = Path(__file__).parent.parent / "clients"
if _CLIENTS.exists() and str(_CLIENTS) not in sys.path:
    sys.path.insert(0, str(_CLIENTS))

from claude_bridge import elevation, oauth  # noqa: E402

TOOL = "set_policy"
FAMILY = "fam0123456789abcdef0123"
CLIENT = "client_test_abc"
# A fixed 64-hex argument-hash standing in for one concrete call's arguments.
# The elevation record's on-disk name is discriminated by req_hash[:16], so any
# stable hex string keeps _save/_load/_elev_path in lockstep.
REQ_HASH = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

HAPPY_REQUEST_BODY = {
    "arrival_request_id": "arq_x",
    "code": "harbor-juniper",
    "status": "pending",
    "notification_sent": True,
}

APPROVED_BODY = {
    "status": "approved",
    "session_token": "svs_SECRET_PLAINTEXT",
    "token_id": "tok123",
    "scope": ["read"],
    "expires_at": "2026-07-04T23:59:59+00:00",
    "grant": {
        "code": "harbor-juniper",
        "decided_at": "2026-07-04T12:00:00+00:00",
        "decided_via": "ntfy_tap",
    },
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def hermetic_storage(monkeypatch, tmp_path):
    """Redirect every module-level storage Path into tmp_path."""
    elev_dir = tmp_path / "elevations"
    audit_dir = tmp_path / "audit"
    tokens_dir = tmp_path / "oauth" / "tokens"
    refresh_dir = tmp_path / "oauth" / "refresh"
    codes_dir = tmp_path / "oauth" / "codes"
    for d in (elev_dir, audit_dir, tokens_dir, refresh_dir, codes_dir):
        d.mkdir(parents=True)
    monkeypatch.setattr(elevation, "_ELEV_DIR", elev_dir)
    monkeypatch.setattr(elevation, "_AUDIT_DIR", audit_dir)
    monkeypatch.setattr(elevation, "_AUDIT_LOG", audit_dir / "destructive_calls.jsonl")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tokens_dir)
    monkeypatch.setattr(oauth, "_REFRESH_DIR", refresh_dir)
    monkeypatch.setattr(oauth, "_CODES_DIR", codes_dir)
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")
    return tmp_path


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = {} if body is None else body

    def json(self):
        return self._body


class FakeDoor:
    """Call recorder + canned-response queue standing in for the Door."""

    def __init__(self):
        self.post_calls = []
        self.get_calls = []
        self.post_responses = []
        self.get_responses = []
        self.post_exc = None
        self.get_exc = None


@pytest.fixture
def door(monkeypatch):
    door = FakeDoor()

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def post(self, url, json=None):
            door.post_calls.append((url, json))
            if door.post_exc is not None:
                raise door.post_exc
            return door.post_responses.pop(0)

        async def get(self, url):
            door.get_calls.append(url)
            if door.get_exc is not None:
                raise door.get_exc
            return door.get_responses.pop(0)

    fake_httpx = types.SimpleNamespace(
        AsyncClient=FakeAsyncClient,
        HTTPError=httpx.HTTPError,
        ConnectError=httpx.ConnectError,
    )
    monkeypatch.setattr(elevation, "httpx", fake_httpx)
    return door


def _ensure(req_hash=REQ_HASH, summary=""):
    return asyncio.run(elevation.ensure_elevation(TOOL, FAMILY, CLIENT, req_hash, summary))


def _write_record(req_hash=REQ_HASH, **overrides):
    """Write an elevation record directly (bypassing the Door)."""
    rec = {
        "elevation_id": "abcd1234",
        "tool": TOOL,
        "family_id": FAMILY,
        "client_id": CLIENT,
        "req_hash": req_hash,
        "rid": "arq_x",
        "code": "harbor-juniper",
        "status": "pending",
        "requested_at": _now().isoformat(),
        "last_poll_at": None,
        "notification_sent": True,
    }
    rec.update(overrides)
    elevation._save_elevation(TOOL, FAMILY, req_hash, rec)
    return rec


def _read_record(req_hash=REQ_HASH):
    return json.loads(elevation._elev_path(TOOL, FAMILY, req_hash).read_text())


def _audit_events():
    log = elevation._AUDIT_LOG
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


class TestDoorUnavailable:
    """Fail closed: no reachable/enabled Door means no destructive tier."""

    def test_unreachable_door_fails_closed(self, door):
        door.post_exc = httpx.ConnectError("boom")
        status = _ensure()
        assert status.state == "unavailable"

    def test_gate_disabled_404_is_unavailable(self, door):
        door.post_responses.append(FakeResponse(404))
        status = _ensure()
        assert status.state == "unavailable"

    def test_rate_limited_429_is_unavailable(self, door):
        door.post_responses.append(FakeResponse(429))
        status = _ensure()
        assert status.state == "unavailable"


class TestHappyRequest:
    def test_request_returns_pending_with_code(self, door):
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status = _ensure()
        assert status.state == "pending"
        assert status.code == "harbor-juniper"

    def test_request_persists_pending_record(self, door):
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        _ensure()
        rec = _read_record()
        assert rec["status"] == "pending"
        assert rec["rid"] == "arq_x"
        assert rec["code"] == "harbor-juniper"

    def test_request_is_audited(self, door):
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        _ensure()
        events = [e["event"] for e in _audit_events()]
        assert "step_up_requested" in events


class TestPollThrottle:
    def test_recent_poll_suppresses_door_get(self, door):
        _write_record(last_poll_at=_now().isoformat())
        status = _ensure()
        assert status.state == "pending"
        assert door.get_calls == []


class TestPollApproved:
    def test_approval_activates_and_keeps_only_the_receipt(self, door, hermetic_storage):
        _write_record(last_poll_at=None)
        door.get_responses.append(FakeResponse(200, dict(APPROVED_BODY)))
        status = _ensure()
        assert status.state == "active"

        rec = _read_record()
        assert rec["status"] == "active"
        assert rec["receipt_token_id"] == "tok123"

        # Plaintext-once invariant: the svs_ session token is a receipt the
        # Door minted, not a credential — it must appear NOWHERE on disk.
        for path in hermetic_storage.rglob("*"):
            if path.is_file():
                assert "svs_SECRET_PLAINTEXT" not in path.read_text(), path


class TestPollDenied:
    def test_denied_then_fresh_request(self, door):
        _write_record(last_poll_at=None)
        door.get_responses.append(FakeResponse(200, {"status": "denied"}))
        status = _ensure()
        assert status.state == "denied"

        # A denied record does not block: the next ensure re-asks the Door.
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status = _ensure()
        assert status.state == "pending"
        assert len(door.post_calls) == 1


class TestActiveLifecycle:
    def test_expired_active_elevation_re_requests(self, door):
        stale = _now() - timedelta(seconds=elevation.ELEVATION_TTL_SECONDS + 60)
        _write_record(status="active", approved_at=stale.isoformat(), receipt_token_id="tok123")
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status = _ensure()
        assert status.state == "pending"
        assert len(door.post_calls) == 1

    def test_fresh_active_elevation_needs_no_door_call(self, door):
        _write_record(status="active", approved_at=_now().isoformat(), receipt_token_id="tok123")
        status = _ensure()
        assert status.state == "active"
        assert door.post_calls == []
        assert door.get_calls == []


class TestSingleUse:
    """One human tap authorizes exactly one execution. After the destructive
    call runs, record_destructive_execution CONSUMES the elevation, so the very
    next call — same tool, same arguments — re-enters the Door."""

    def test_execution_consumes_elevation_and_next_call_re_requests(self, door):
        # Start from a fresh, valid active elevation.
        _write_record(status="active", approved_at=_now().isoformat(), receipt_token_id="tok123")
        status = _ensure()
        assert status.state == "active"
        assert door.post_calls == []  # active → no Door call

        # Execute → consume the single-use elevation.
        elevation.record_destructive_execution(TOOL, FAMILY, CLIENT, REQ_HASH)
        assert not elevation._elev_path(TOOL, FAMILY, REQ_HASH).exists()

        # A subsequent call with the SAME req_hash finds no record and asks the
        # Door anew — per-use consent, not per-window.
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status = _ensure()
        assert status.state == "pending"
        assert len(door.post_calls) == 1

    def test_execution_is_audited_before_consuming(self, door):
        _write_record(status="active", approved_at=_now().isoformat(), receipt_token_id="tok123")
        _ensure()
        elevation.record_destructive_execution(TOOL, FAMILY, CLIENT, REQ_HASH)
        events = [e["event"] for e in _audit_events()]
        assert "destructive_executed" in events


class TestArgumentBinding:
    """The approval binds to the exact call the human saw: a different-argument
    call gets a different hash → a different record → its own fresh tap."""

    def test_hash_differs_by_arguments_and_is_stable(self):
        _, h_a = elevation.summarize_and_hash(TOOL, {"policy": "a"})
        _, h_b = elevation.summarize_and_hash(TOOL, {"policy": "b"})
        _, h_a2 = elevation.summarize_and_hash(TOOL, {"policy": "a"})
        assert h_a != h_b  # different arguments → different hash
        assert h_a == h_a2  # identical arguments → identical hash

    def test_active_elevation_for_one_hash_does_not_satisfy_another(self, door):
        _, hash_a = elevation.summarize_and_hash(TOOL, {"policy": "a"})
        _, hash_b = elevation.summarize_and_hash(TOOL, {"policy": "b"})

        # An ACTIVE elevation bound to arguments A (approved_at is load-bearing:
        # its absence would make ensure treat the record as stale).
        _write_record(
            req_hash=hash_a,
            status="active",
            approved_at=_now().isoformat(),
            receipt_token_id="tok123",
        )

        # A call for arguments B lands on a DIFFERENT file → no record → the
        # Door is asked anew.
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status_b = asyncio.run(elevation.ensure_elevation(TOOL, FAMILY, CLIENT, hash_b))
        assert status_b.state == "pending"
        assert len(door.post_calls) == 1

        # …while the A elevation is untouched and still active (no Door call).
        status_a = asyncio.run(elevation.ensure_elevation(TOOL, FAMILY, CLIENT, hash_a))
        assert status_a.state == "active"
        assert len(door.post_calls) == 1  # unchanged — A never hit the Door


class TestSummary:
    """The redacted summary is what Anthony sees at the Door: scalars pass
    (truncated), non-scalars collapse to <type>, and it reaches the payload."""

    def test_truncates_long_values_and_redacts_non_scalars(self):
        summary, _ = elevation.summarize_and_hash(
            TOOL,
            {"long": "x" * 100, "obj": {"nested": 1}, "scalar": 42},
        )
        # Long scalar is truncated with an ellipsis (never leaked whole).
        assert "…" in summary
        assert "x" * 100 not in summary
        # Non-scalar values are redacted to their type, not serialized.
        assert "obj=<dict>" in summary
        assert "nested" not in summary
        # Plain scalars pass through.
        assert "scalar=42" in summary

    def test_summary_reaches_door_seat_description(self, door):
        summary, req_hash = elevation.summarize_and_hash(TOOL, {"policy": "coherence"})
        assert summary == "policy=coherence"
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        asyncio.run(elevation.ensure_elevation(TOOL, FAMILY, CLIENT, req_hash, summary))

        _, posted = door.post_calls[0]
        assert summary in posted["seat_description"]
        assert "policy=coherence" in posted["seat_description"]


class TestDuplicateDoorRowIsNotBound:
    """Lane 2026-11-11 (door-and-signals-fix), commit 2.

    The Door reuses a pending row when the same source_instance and requester
    ip ask again within 60 seconds, and for connector step-ups both are
    constants. So a SECOND, DIFFERENT call made a few seconds after a first
    one was handed the FIRST call's request id and code, flagged
    ``duplicate_of_recent_request: true``. The connector ignored the flag,
    saved an elevation for the second call's argument hash pointing at the
    first call's row, and Anthony's tap on the first call's summary approved
    whichever call was retried first.

    The connector now sends its argument hash as ``request_fingerprint`` and
    refuses to bind a duplicate reply unless the Door echoes that same
    fingerprint back. A Door that has not been updated echoes nothing, so it
    is refused on the flag alone.
    """

    _, HASH_A = elevation.summarize_and_hash("signals_summary", {"mode": "list"})
    _, HASH_B = elevation.summarize_and_hash("signals_summary", {"mode": "summary"})

    def _two_calls(self, door, second_body):
        door.post_responses.append(
            FakeResponse(201, dict(HAPPY_REQUEST_BODY, request_fingerprint=self.HASH_A))
        )
        door.post_responses.append(FakeResponse(201, second_body))
        first = _ensure(req_hash=self.HASH_A, summary="mode=list")
        second = _ensure(req_hash=self.HASH_B, summary="mode=summary")
        return first, second

    def test_the_request_names_its_fingerprint(self, door):
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        _ensure(req_hash=self.HASH_A)
        _, posted = door.post_calls[0]
        assert posted["request_fingerprint"] == self.HASH_A
        # The Door accepts letters, digits, _ and -, at most 128 characters.
        assert len(self.HASH_A) == 64 and all(c in "0123456789abcdef" for c in self.HASH_A)

    def test_a_second_different_call_is_not_bound_to_the_first_row(self, door):
        """RED on the unchanged code: the second call came back pending with the
        first call's code and an elevation file bound to the first call's rid."""
        old_door_duplicate = {
            "arrival_request_id": "arq_x",
            "code": "harbor-juniper",
            "status": "pending",
            "notification_sent": True,
            "duplicate_of_recent_request": True,
        }
        first, second = self._two_calls(door, old_door_duplicate)
        assert first.state == "pending"
        assert second.state == "unavailable"
        assert second.code is None, "the first call's pairing code must not be handed out"
        assert not elevation._elev_path(TOOL, FAMILY, self.HASH_B).exists()
        # The first call's pending record is untouched.
        assert _read_record(self.HASH_A)["rid"] == "arq_x"

    def test_the_refusal_tells_the_seat_to_repeat_the_same_call(self, door):
        _, second = self._two_calls(
            door,
            dict(HAPPY_REQUEST_BODY, duplicate_of_recent_request=True),
        )
        detail = second.detail.lower()
        assert "another approval request" in detail
        assert "still waiting" in detail
        assert "same call" in detail and "same arguments" in detail
        assert "about a minute" in detail

    def test_a_duplicate_echoing_another_fingerprint_is_refused(self, door):
        _, second = self._two_calls(
            door,
            dict(
                HAPPY_REQUEST_BODY,
                duplicate_of_recent_request=True,
                request_fingerprint=self.HASH_A,
            ),
        )
        assert second.state == "unavailable"
        assert not elevation._elev_path(TOOL, FAMILY, self.HASH_B).exists()

    def test_the_refusal_is_audited_and_is_not_a_request(self, door):
        self._two_calls(door, dict(HAPPY_REQUEST_BODY, duplicate_of_recent_request=True))
        events = [e["event"] for e in _audit_events()]
        assert events.count("step_up_requested") == 1  # the first call only
        assert "step_up_duplicate_refused" in events

    def test_a_duplicate_echoing_this_fingerprint_behaves_as_today(self, door):
        """Preservation: the Door handed back THIS call's own row (the same ask
        repeated inside the window), so it is bound as before."""
        door.post_responses.append(
            FakeResponse(
                201,
                dict(
                    HAPPY_REQUEST_BODY,
                    duplicate_of_recent_request=True,
                    request_fingerprint=self.HASH_B,
                ),
            )
        )
        status = _ensure(req_hash=self.HASH_B)
        assert status.state == "pending"
        assert status.code == "harbor-juniper"
        assert _read_record(self.HASH_B)["rid"] == "arq_x"

    def test_a_non_duplicate_reply_behaves_as_today(self, door):
        """Preservation: an updated Door gives a different ask its own row."""
        own_row = dict(
            HAPPY_REQUEST_BODY,
            arrival_request_id="arq_y",
            code="cedar-lantern",
            request_fingerprint=self.HASH_B,
        )
        first, second = self._two_calls(door, own_row)
        assert first.state == second.state == "pending"
        assert second.code == "cedar-lantern"
        assert _read_record(self.HASH_B)["rid"] == "arq_y"


# The exact 422 body the Door at bridge 813a53c returns for a request carrying
# a field it does not know (captured 2026-11-11 from the real in-process app,
# stack-builder-r2/probe422.py; every store under a temp root). The Door sets
# extra="forbid" and refuses with a failure_class of "malformed" and the list
# of fields it accepts, which does not include request_fingerprint.
_ACCEPTED = [
    "source_instance",
    "seat_description",
    "requested_scope",
    "scope",
    "owner_pubkey",
    "key_id",
    "requested_ttl_hours",
]


def _old_door_422(unknown="request_fingerprint"):
    return FakeResponse(
        422,
        {
            "detail": [
                f"body: Value error, unknown field(s): {unknown}. This endpoint accepts only: "
                + ", ".join(_ACCEPTED)
                + " ('scope' is an accepted alias of 'requested_scope'). Refused rather than "
                "ignored — a dropped field reads as an honoured one."
            ],
            "accepted_fields": list(_ACCEPTED),
            "failure_class": "malformed",
        },
    )


class TestOldDoorRefusesTheFingerprintField:
    """Lane 2026-11-11 round 2, R2-1 (commit 2). A Door that has not been
    updated answers the new field with HTTP 422. The connector retries the same
    request once without the field, then applies the old-Door rule (a reply
    flagged duplicate_of_recent_request is not this call's own). The stack must
    not depend on deploy order, and a bridge rollback must not break step-ups."""

    def test_422_naming_the_field_is_retried_once_without_it(self, door):
        door.post_responses.append(_old_door_422())
        door.post_responses.append(FakeResponse(201, dict(HAPPY_REQUEST_BODY)))
        status = _ensure()
        assert status.state == "pending"
        assert status.code == "harbor-juniper"
        assert len(door.post_calls) == 2
        assert door.post_calls[0][1]["request_fingerprint"] == REQ_HASH
        assert "request_fingerprint" not in door.post_calls[1][1]
        # Same request otherwise.
        first = dict(door.post_calls[0][1])
        first.pop("request_fingerprint")
        assert first == door.post_calls[1][1]
        assert _read_record()["rid"] == "arq_x"

    def test_the_retry_still_refuses_a_duplicate_row(self, door):
        door.post_responses.append(_old_door_422())
        door.post_responses.append(
            FakeResponse(201, dict(HAPPY_REQUEST_BODY, duplicate_of_recent_request=True))
        )
        status = _ensure()
        assert status.state == "unavailable"
        assert status.code is None
        assert not elevation._elev_path(TOOL, FAMILY, REQ_HASH).exists()
        assert "step_up_duplicate_refused" in [e["event"] for e in _audit_events()]

    def test_a_422_on_the_retry_is_not_retried_again(self, door):
        door.post_responses.append(_old_door_422())
        door.post_responses.append(FakeResponse(422, {"detail": ["something else"]}))
        status = _ensure()
        assert status.state == "unavailable"
        assert "422" in status.detail
        assert len(door.post_calls) == 2

    def test_a_422_about_other_fields_is_not_retried(self, door):
        door.post_responses.append(_old_door_422(unknown="request_fingerprint, other_field"))
        status = _ensure()
        assert status.state == "unavailable"
        assert "422" in status.detail
        assert len(door.post_calls) == 1

    def test_a_422_that_merely_mentions_the_word_is_not_retried(self, door):
        door.post_responses.append(
            FakeResponse(422, {"detail": "request_fingerprint is a lovely word"})
        )
        status = _ensure()
        assert status.state == "unavailable"
        assert len(door.post_calls) == 1

    def test_a_422_whose_accepted_list_includes_the_field_is_not_retried(self, door):
        body = _old_door_422().json()
        body["accepted_fields"].append("request_fingerprint")
        door.post_responses.append(FakeResponse(422, body))
        status = _ensure()
        assert status.state == "unavailable"
        assert len(door.post_calls) == 1

    def test_a_422_with_a_non_json_body_is_not_retried(self, door):
        class Raw(FakeResponse):
            def json(self):
                raise ValueError("not json")

        door.post_responses.append(Raw(422))
        status = _ensure()
        assert status.state == "unavailable"
        assert len(door.post_calls) == 1
