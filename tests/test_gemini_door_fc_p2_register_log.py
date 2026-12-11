"""P2 (first connection, 2026-12-07): the registration route logs one INFO line
per request saying what the client asked for: the body's top-level key names,
the VALUES of token_endpoint_auth_method, grant_types, response_types, scope
and application_type only (each cut to 120 characters), and what the door
answered for the auth method. Nothing else from the body; the answer stays
`none` with no secret."""

from __future__ import annotations

import json
import logging

import pytest
from gemini_bridge import oauth

from tests import _gemini_fc_common as fc

PREFIX = "Gemini door registration asked:"
LOGO = "https://logo-canary.example/never-in-the-log.png"
NAME = "client-name-canary-never-in-the-log"


@pytest.fixture
def base(tmp_path, monkeypatch):
    return fc.isolate(tmp_path, monkeypatch)


def _register(meta, caplog):
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=oauth.logger.name):
        sent = fc.run(
            oauth.handle_register,
            fc.scope(path="/gemini/oauth/register"),
            json.dumps(meta).encode() if not isinstance(meta, bytes) else meta,
        )
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith(PREFIX)]
    levels = [r.levelno for r in caplog.records if r.getMessage().startswith(PREFIX)]
    return sent, lines, levels


def _google_like():
    return {
        "redirect_uris": [fc.G_CALLBACK],
        "client_name": NAME,
        "logo_uri": LOGO,
        "token_endpoint_auth_method": "client_secret_basic",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": "ring1",
        "application_type": "web",
    }


def test_one_line_with_the_asked_values_and_the_answer(base, caplog):
    sent, lines, levels = _register(_google_like(), caplog)
    assert fc.status(sent) == 201
    reply = json.loads(fc.body(sent))
    assert reply["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in reply
    assert len(lines) == 1 and levels == [logging.INFO]
    line = lines[0]
    for key in (
        "redirect_uris",
        "client_name",
        "logo_uri",
        "token_endpoint_auth_method",
        "grant_types",
        "response_types",
        "scope",
        "application_type",
    ):
        assert key in line, key
    assert 'token_endpoint_auth_method="client_secret_basic"' in line
    assert 'grant_types=["authorization_code", "refresh_token"]' in line
    assert 'response_types=["code"]' in line
    assert 'scope="ring1"' in line
    assert 'application_type="web"' in line
    assert "answered_auth_method=none" in line


def test_no_redirect_uri_and_no_other_value_in_the_line(base, caplog):
    _, lines, _ = _register(_google_like(), caplog)
    line = lines[0]
    assert fc.G_CALLBACK not in line
    assert "googleusercontent" not in line
    assert LOGO not in line and "logo-canary" not in line
    assert NAME not in line


def test_absent_fields_are_named_absent(base, caplog):
    _, lines, _ = _register({"redirect_uris": [fc.G_CALLBACK]}, caplog)
    assert len(lines) == 1
    assert "token_endpoint_auth_method=absent" in lines[0]
    assert "application_type=absent" in lines[0]


def test_each_value_is_cut_to_120_characters_and_cannot_break_the_line(base, caplog):
    meta = _google_like()
    meta["token_endpoint_auth_method"] = "x" * 300
    meta["scope"] = "a\nfake log line"
    _, lines, _ = _register(meta, caplog)
    line = lines[0]
    assert "\n" not in line
    assert "x" * 121 not in line
    assert "x" * 100 in line


def test_a_refused_registration_still_leaves_one_line(base, caplog):
    meta = _google_like()
    meta["redirect_uris"] = ["https://evil.example/r/x"]
    sent, lines, _ = _register(meta, caplog)
    assert fc.status(sent) == 400
    assert len(lines) == 1
    assert "evil.example" not in lines[0]
    assert 'token_endpoint_auth_method="client_secret_basic"' in lines[0]


def test_a_repeated_registration_leaves_one_line_each_time(base, caplog):
    _register(_google_like(), caplog)
    sent, lines, _ = _register(_google_like(), caplog)
    assert fc.status(sent) == 201
    assert len(lines) == 1


def test_key_names_are_bounded(base, caplog):
    meta = _google_like()
    for i in range(200):
        meta[f"k{i:03d}_" + "z" * 300] = i
    _, lines, _ = _register(meta, caplog)
    line = lines[0]
    assert "z" * 121 not in line
    assert len(line) < 4000
    assert "more" in line
