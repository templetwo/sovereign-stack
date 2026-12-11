"""Values a caller presents to the Gemini door's sign-in (a build ruling of 2026-12-07,
from the commit review of the fork).

A one-time code, an access pass and a refresh pass were joined to a storage
folder with ".json" and no check of their shape, and the code exchange removes
the file it finds. Now a presented value that does not have the exact shape
this module mints is "not found" before any path is built; and a built path
must sit directly in its storage folder.

Every attack value is aimed at a JSON file PLANTED outside the storage folder
and in a sibling folder; neither may be read or removed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import urllib.parse
from html import unescape as html_unescape

import pytest
from gemini_bridge import oauth

CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"


def _scope(method="POST", path="/gemini/oauth/token", query=""):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 1),
    }


def _run(handler, scope, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent[0]["status"], b"".join(
        m.get("body", b"") for m in sent if m["type"] == "http.response.body"
    )


def _form(d):
    return urllib.parse.urlencode(d).encode()


@pytest.fixture
def store(tmp_path, monkeypatch):
    base = tmp_path / "gemini_bridge" / "oauth"
    for name in ("codes", "tokens", "refresh", "approvals"):
        (base / name).mkdir(parents=True)
    monkeypatch.setattr(oauth, "_CODES_DIR", base / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", base / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", base / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", base / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "gemini_bridge" / "oauth_clients.json")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
    oauth._save_clients(
        {
            "gemini-c": {
                "client_id": "gemini-c",
                "redirect_uris": [CALLBACK],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )
    # Planted files: one OUTSIDE the storage folder, one in a SIBLING folder.
    record = {
        "client_id": "gemini-c",
        "redirect_uri": CALLBACK,
        "code_challenge": "x",
        "issued_at": "2099-01-01T00:00:00+00:00",
        "token_type": "access",
        "substrate": "gemini-google",
        "audience": oauth.CANONICAL_RESOURCE,
        "family_id": "planted",
        "status": "active",
        "expires_at": "2099-01-01T00:00:00+00:00",
    }
    outside = tmp_path / "planted.json"
    sibling = base / "tokens" / "planted.json"
    outside.write_text(json.dumps(record))
    sibling_dir_file = base / "approvals" / "planted.json"
    sibling_dir_file.write_text(json.dumps(record))
    return {
        "tmp": tmp_path,
        "base": base,
        "outside": outside,
        "sibling": sibling_dir_file,
        "in_tokens": sibling.write_text(json.dumps(record)) and sibling,
    }


def _attacks(store):
    outside_rel = "../../../planted"  # codes/ -> oauth/ -> gemini_bridge/ -> tmp
    return [
        outside_rel,
        "../approvals/planted",
        str(store["tmp"] / "planted"),
        "planted\x00",
        "a" * 5000,
        "",
        "x/y",
        "..",
        "planted",
    ]


def _unchanged(store):
    assert store["outside"].exists() and store["sibling"].exists()


def test_attack_values_at_the_code_exchange_read_and_remove_nothing(store):
    for value in _attacks(store):
        status, body = _run(
            oauth.handle_token,
            _scope(),
            _form(
                {
                    "grant_type": "authorization_code",
                    "code": value,
                    "code_verifier": "v",
                    "redirect_uri": CALLBACK,
                    "client_id": "gemini-c",
                }
            ),
        )
        assert status == 400 and b"not found" in body, (value[:40], body)
        _unchanged(store)


def test_attack_values_at_refresh_and_revoke_and_the_door_read_nothing(store):
    for value in _attacks(store):
        status, body = _run(
            oauth.handle_token,
            _scope(),
            _form({"grant_type": "refresh_token", "refresh_token": value, "client_id": "gemini-c"}),
        )
        assert status == 400, value[:40]
        status, _ = _run(
            oauth.handle_revoke, _scope(path="/gemini/oauth/revoke"), _form({"token": value})
        )
        assert status == 200
        assert oauth.load_valid_access(value) is None, value[:40]
        _unchanged(store)


@pytest.mark.parametrize("value", [None, 7, b"bytes", ["x"], {"a": 1}])
def test_non_string_values_are_not_found(store, value):
    assert oauth.load_valid_access(value) is None
    assert oauth._load_code(value) is None
    assert oauth._load_record("refresh", value) is None
    assert oauth._token_path("access", value) is None


def test_a_planted_file_named_like_a_valid_shape_outside_is_still_unreachable(store):
    # Even a right-shaped value only ever resolves inside its own folder.
    p = oauth._token_path("access", "a" * 64)
    assert p is not None and p.parent == oauth._TOKENS_DIR


def test_right_shaped_values_never_issued_are_not_found(store):
    code = secrets.token_urlsafe(32)
    status, body = _run(
        oauth.handle_token,
        _scope(),
        _form(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": "v",
                "redirect_uri": CALLBACK,
                "client_id": "gemini-c",
            }
        ),
    )
    assert status == 400 and b"not found" in body
    assert oauth.load_valid_access(secrets.token_hex(32)) is None
    assert oauth._load_record("refresh", "gbr_" + secrets.token_urlsafe(32)) is None


def test_the_shapes_are_the_minted_shapes():
    pair = oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, "fam")
    assert re.fullmatch(r"[0-9a-f]{64}", pair["access_token"])
    assert re.fullmatch(r"gbr_[A-Za-z0-9_-]{43}", pair["refresh_token"])
    assert oauth._valid_presented("code", secrets.token_urlsafe(32))


def test_a_minted_code_and_pass_still_work_and_a_code_is_single_use(store, monkeypatch):
    async def request(**kw):
        return {"approval_id": "apr_" + secrets.token_urlsafe(24), "code": kw["code"]}

    async def confirm(aid):
        return {"approved": True}

    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    monkeypatch.setattr(oauth, "_bridge_approval_confirm", confirm)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": "gemini-c",
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    status, html = _run(
        oauth.handle_authorize, _scope(method="GET", path="/gemini/oauth/authorize", query=q)
    )
    assert status == 200
    aid = re.search(rb'name="approval_id" value="([^"]*)"', html).group(1).decode()
    sent = []

    async def receive():
        return {
            "type": "http.request",
            "body": _form(
                {
                    "action": "approve",
                    "approval_id": aid,
                    "client_id": "gemini-c",
                    "redirect_uri": CALLBACK,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            ),
            "more_body": False,
        }

    async def send(m):
        sent.append(m)

    asyncio.run(oauth.handle_authorize(_scope(path="/gemini/oauth/authorize"), receive, send))
    # A page, not a 302 (first connection, P3): the address is in the refresh.
    assert sent[0]["status"] == 200
    page = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    found = re.search(rb'http-equiv="refresh" content="0;url=([^"]*)"', page)
    loc = html_unescape(found.group(1).decode())
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)["code"][0]
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": CALLBACK,
        "client_id": "gemini-c",
    }
    status, body = _run(oauth.handle_token, _scope(), _form(form))
    assert status == 200
    tokens = json.loads(body)
    assert oauth.load_valid_access(tokens["access_token"]) is not None
    status, _ = _run(oauth.handle_token, _scope(), _form(form))
    assert status == 400  # single use
    status, body = _run(
        oauth.handle_token,
        _scope(),
        _form(
            {
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": "gemini-c",
            }
        ),
    )
    assert status == 200 and json.loads(body)["refresh_token"] == tokens["refresh_token"]
    _unchanged(store)
