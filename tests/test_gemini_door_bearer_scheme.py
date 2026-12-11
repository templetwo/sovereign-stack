"""The `Bearer` scheme name at /gemini/mcp is matched without regard to case
(the Gemini door tidy-up; RFC 7235 section 2.1: "the scheme name is case-insensitive").

Nothing else about the gate moves: the pass is still the one token after the
scheme and its space, only the first Authorization header is read, and every
other scheme is refused. A request that gets past the gate is shown cheaply: a
GET with a valid pass answers 405 (the door is POST only), a refused one 401.
"""

from __future__ import annotations

import asyncio

import pytest
from gemini_bridge import mcp_http, oauth


@pytest.fixture
def door_pass(tmp_path, monkeypatch):
    for name in ("codes", "tokens", "refresh", "approvals"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(oauth, "_CODES_DIR", tmp_path / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tmp_path / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", tmp_path / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")
    minted = oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, "fam-bearer")
    assert oauth.load_valid_access(minted["access_token"]) is not None
    return minted["access_token"]


def _status(*header_values: str) -> int:
    headers = [(b"authorization", v.encode()) for v in header_values]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/gemini/mcp",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 5000),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(mcp_http.handle_gemini_mcp(scope, receive, send))
    return sent[0]["status"]


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "BeArEr"])
def test_t3_the_scheme_name_in_any_case_is_served(door_pass, scheme):
    assert _status(f"{scheme} {door_pass}") == 405


@pytest.mark.parametrize(
    "value",
    [
        "Basic {p}",
        "basic {p}",
        "Bearer",
        "bearer",
        "Bearer ",
        "Bearer a b",
        "Bearer {p} b",
        "bearer {p} {p}",
        "",
        "{p}",
        "Bearer{p}",
        "Bearer\t{p}",
        "Bearerx {p}",
        "XBearer {p}",
        "Token {p}",
    ],
)
def test_t3_everything_else_gets_401(door_pass, value):
    assert _status(value.format(p=door_pass)) == 401


def test_t3_no_authorization_header_gets_401(door_pass):
    assert _status() == 401


def test_t3_only_the_first_authorization_header_is_read(door_pass):
    assert _status("Basic x", f"Bearer {door_pass}") == 401
    assert _status("", f"bearer {door_pass}") == 401
    assert _status(f"bEARER {door_pass}", "Basic x") == 405


def test_t3_a_pass_this_door_did_not_mint_is_refused_in_any_case(door_pass):
    other = "0" * 64
    for scheme in ("Bearer", "bearer", "BEARER"):
        assert _status(f"{scheme} {other}") == 401
