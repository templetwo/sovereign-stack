"""P1 (first connection, 2026-12-07): the exchange, refresh and revoke routes
take the client's id from an `Authorization: Basic` header when the body
carries none (RFC 6749 section 2.3.1: the user part, form-url-decoded). The
password part is ignored: this door issues no secret and checks none. PKCE and
the audience check stay the proof. Body and header disagreeing, or a malformed
Basic header, is invalid_client. The body-only path is unchanged."""

from __future__ import annotations

import base64
import json

import pytest
from gemini_bridge import oauth

from tests import _gemini_fc_common as fc


@pytest.fixture
def base(tmp_path, monkeypatch):
    return fc.isolate(tmp_path, monkeypatch)


def _error(sent):
    return json.loads(fc.body(sent)).get("error")


MALFORMED = [
    (b"authorization", b"Basic !!!not-base64!!!"),
    (b"authorization", b"Basic " + base64.b64encode(b"no-colon-here")),
    (b"authorization", b"Basic " + base64.b64encode(b":password-only")),
    (b"authorization", b"Basic " + base64.b64encode(b"\xff\xfe:x")),
    (b"authorization", b"Basic"),
    (b"authorization", b"Basic "),
]


# ── the code exchange ───────────────────────────────────────────────────────


def test_exchange_with_the_id_only_in_a_basic_header_succeeds(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, body_client=None, hdrs=[fc.basic(fc.CLIENT)])
    assert fc.status(sent) == 200
    tokens = json.loads(fc.body(sent))
    record = oauth.load_valid_access(tokens["access_token"])
    assert record is not None and record["client_id"] == fc.CLIENT


def test_the_password_part_is_ignored(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(
        code, verifier, body_client=None, hdrs=[fc.basic(fc.CLIENT, "anything-at-all")]
    )
    assert fc.status(sent) == 200


def test_the_user_part_is_form_url_decoded(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, body_client=None, hdrs=[fc.basic("gemini%2Dtest-client")])
    assert fc.status(sent) == 200


def test_the_scheme_name_is_case_insensitive(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    raw = base64.b64encode(f"{fc.CLIENT}:".encode())
    sent = fc.exchange(code, verifier, body_client=None, hdrs=[(b"authorization", b"bAsIc " + raw)])
    assert fc.status(sent) == 200


def test_a_wrong_id_in_the_header_is_refused(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, body_client=None, hdrs=[fc.basic("gemini-someone-else")])
    assert fc.status(sent) in (400, 401)
    assert _error(sent) == "invalid_client"
    assert list((base / "tokens").glob("*.json")) == []


def test_body_and_header_disagreeing_is_refused_and_does_not_spend_the_code(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, hdrs=[fc.basic("gemini-someone-else")])
    assert fc.status(sent) in (400, 401)
    assert _error(sent) == "invalid_client"
    assert list((base / "tokens").glob("*.json")) == []
    # Refused before the code was looked up: the owner's tap is not burned.
    assert fc.status(fc.exchange(code, verifier)) == 200


def test_body_and_header_agreeing_succeeds(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    assert fc.status(fc.exchange(code, verifier, hdrs=[fc.basic(fc.CLIENT)])) == 200


@pytest.mark.parametrize("header", MALFORMED)
def test_a_malformed_basic_header_is_invalid_client(base, header):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, hdrs=[header])
    assert fc.status(sent) in (400, 401)
    assert _error(sent) == "invalid_client"
    assert list((base / "tokens").glob("*.json")) == []


def test_a_bearer_header_is_not_a_basic_header_and_changes_nothing(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, hdrs=[(b"authorization", b"Bearer whatever")])
    assert fc.status(sent) == 200


def test_the_body_only_path_is_unchanged(base):
    verifier, code, _ = fc.sign_in_to_code(base)
    assert fc.status(fc.exchange(code, verifier)) == 200
    verifier, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, verifier, body_client="gemini-someone-else")
    assert fc.status(sent) == 400 and _error(sent) == "invalid_client"


def test_pkce_is_still_the_proof_with_a_header(base):
    _, code, _ = fc.sign_in_to_code(base)
    sent = fc.exchange(code, "wrong-verifier", body_client=None, hdrs=[fc.basic(fc.CLIENT)])
    assert fc.status(sent) == 400 and _error(sent) == "invalid_grant"


# ── refresh ─────────────────────────────────────────────────────────────────


def test_refresh_with_the_id_only_in_a_basic_header_succeeds(base):
    tokens = fc.tokens_for(base)
    sent = fc.refresh(tokens["refresh_token"], body_client=None, hdrs=[fc.basic(fc.CLIENT)])
    assert fc.status(sent) == 200
    assert json.loads(fc.body(sent))["refresh_token"] == tokens["refresh_token"]


def test_refresh_with_a_wrong_header_id_is_refused(base):
    tokens = fc.tokens_for(base)
    sent = fc.refresh(tokens["refresh_token"], body_client=None, hdrs=[fc.basic("gemini-x")])
    assert fc.status(sent) in (400, 401) and _error(sent) == "invalid_client"


def test_refresh_with_body_and_header_disagreeing_is_refused(base):
    tokens = fc.tokens_for(base)
    sent = fc.refresh(tokens["refresh_token"], hdrs=[fc.basic("gemini-x")])
    assert fc.status(sent) in (400, 401) and _error(sent) == "invalid_client"


@pytest.mark.parametrize("header", MALFORMED)
def test_refresh_with_a_malformed_header_is_refused(base, header):
    tokens = fc.tokens_for(base)
    sent = fc.refresh(tokens["refresh_token"], hdrs=[header])
    assert fc.status(sent) in (400, 401) and _error(sent) == "invalid_client"


def test_refresh_body_only_is_unchanged(base):
    tokens = fc.tokens_for(base)
    assert fc.status(fc.refresh(tokens["refresh_token"])) == 200


# ── revoke ──────────────────────────────────────────────────────────────────


def _revoke(token, *, body_client=fc.CLIENT, hdrs=None):
    f = {"token": token}
    if body_client is not None:
        f["client_id"] = body_client
    return fc.run(
        oauth.handle_revoke,
        fc.scope(path="/gemini/oauth/revoke", headers=hdrs or []),
        fc.form(f),
    )


def test_revoke_with_the_id_only_in_a_basic_header_revokes(base):
    tokens = fc.tokens_for(base)
    sent = _revoke(tokens["access_token"], body_client=None, hdrs=[fc.basic(fc.CLIENT)])
    assert fc.status(sent) == 200
    assert oauth.load_valid_access(tokens["access_token"]) is None


def test_revoke_with_a_wrong_header_id_revokes_nothing(base):
    """As with a wrong id in the body today: 200 (RFC 7009, no oracle), and the
    family stays in force."""
    tokens = fc.tokens_for(base)
    sent = _revoke(tokens["access_token"], body_client=None, hdrs=[fc.basic("gemini-x")])
    assert fc.status(sent) == 200
    assert oauth.load_valid_access(tokens["access_token"]) is not None


def test_revoke_with_body_and_header_disagreeing_is_refused(base):
    tokens = fc.tokens_for(base)
    sent = _revoke(tokens["access_token"], hdrs=[fc.basic("gemini-x")])
    assert fc.status(sent) in (400, 401) and _error(sent) == "invalid_client"
    assert oauth.load_valid_access(tokens["access_token"]) is not None


@pytest.mark.parametrize("header", MALFORMED)
def test_revoke_with_a_malformed_header_is_refused(base, header):
    tokens = fc.tokens_for(base)
    sent = _revoke(tokens["access_token"], hdrs=[header])
    assert fc.status(sent) in (400, 401) and _error(sent) == "invalid_client"
    assert oauth.load_valid_access(tokens["access_token"]) is not None


def test_revoke_body_only_is_unchanged(base):
    tokens = fc.tokens_for(base)
    assert fc.status(_revoke(tokens["access_token"])) == 200
    assert oauth.load_valid_access(tokens["access_token"]) is None
