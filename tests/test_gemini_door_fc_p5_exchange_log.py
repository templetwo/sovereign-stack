"""P5 (first connection, 2026-12-07): the exchange route logs one INFO line for
every request: the grant type (a fixed word), where the client id came from
(body, basic, none), and the outcome as a fixed word or the OAuth error code.
No values: no code, verifier, pass or client id."""

from __future__ import annotations

import json
import logging

import pytest
from gemini_bridge import oauth

from tests import _gemini_fc_common as fc

PREFIX = "Gemini door exchange:"


@pytest.fixture
def base(tmp_path, monkeypatch):
    return fc.isolate(tmp_path, monkeypatch)


def _lines(caplog):
    return [r for r in caplog.records if r.getMessage().startswith(PREFIX)]


def _one(caplog):
    recs = _lines(caplog)
    assert len(recs) == 1, len(recs)
    assert recs[0].levelno == logging.INFO
    return recs[0].getMessage()


def _clean(line, *secrets_):
    for s in secrets_:
        assert s and s not in line, "a value reached the exchange line"
    assert fc.CLIENT not in line


def test_a_successful_exchange_leaves_exactly_one_line(base, caplog):
    verifier, code, _ = fc.sign_in_to_code(base)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.exchange(code, verifier)
    assert fc.status(sent) == 200
    tokens = json.loads(fc.body(sent))
    line = _one(caplog)
    assert "grant=authorization_code" in line
    assert "client_id_from=body" in line
    assert "outcome=issued" in line
    _clean(line, code, verifier, tokens["access_token"], tokens["refresh_token"])


def test_a_refused_exchange_leaves_exactly_one_line(base, caplog):
    _, code, _ = fc.sign_in_to_code(base)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.exchange(
            code, "a-wrong-verifier-value", body_client=None, hdrs=[fc.basic(fc.CLIENT)]
        )
    assert fc.status(sent) == 400
    line = _one(caplog)
    assert "grant=authorization_code" in line
    assert "client_id_from=basic" in line
    assert "outcome=invalid_grant" in line
    _clean(line, code, "a-wrong-verifier-value")


def test_no_client_id_at_all_is_named_none(base, caplog):
    verifier, code, _ = fc.sign_in_to_code(base)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.exchange(code, verifier, body_client=None)
    assert fc.status(sent) == 400
    line = _one(caplog)
    assert "client_id_from=none" in line and "outcome=invalid_client" in line
    _clean(line, code, verifier)


def test_a_malformed_header_leaves_one_line(base, caplog):
    verifier, code, _ = fc.sign_in_to_code(base)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        fc.exchange(code, verifier, hdrs=[(b"authorization", b"Basic !!!")])
    line = _one(caplog)
    assert "outcome=invalid_client" in line
    _clean(line, code, verifier)


def test_a_refresh_leaves_one_line(base, caplog):
    tokens = fc.tokens_for(base)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.refresh(tokens["refresh_token"])
    assert fc.status(sent) == 200
    line = _one(caplog)
    assert "grant=refresh_token" in line and "outcome=refreshed" in line
    _clean(line, tokens["refresh_token"], tokens["access_token"])


def test_an_unknown_grant_is_named_other(base, caplog):
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.run(
            oauth.handle_token,
            fc.scope(),
            fc.form({"grant_type": "grant-canary-value", "client_id": fc.CLIENT}),
        )
    assert fc.status(sent) == 400
    line = _one(caplog)
    assert "grant=other" in line and "outcome=unsupported_grant_type" in line
    assert "grant-canary-value" not in line
    _clean(line)


def test_an_oversized_body_leaves_one_line(base, caplog, monkeypatch):
    monkeypatch.setattr(oauth, "MAX_OAUTH_BODY_BYTES", 64)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.run(
            oauth.handle_token, fc.scope(), b"grant_type=authorization_code&" + b"x" * 200
        )
    assert fc.status(sent) == 413
    line = _one(caplog)
    assert "outcome=request_entity_too_large" in line
