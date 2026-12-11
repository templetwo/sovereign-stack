"""The waiting page's poll route at the Gemini door (a build ruling of 2026-12-07,
from the commit review of the fork).

GET /gemini/oauth/authorize/status takes `approval_id` from a public query and
the door forwards it in the PATH of a loopback GET to the bridge, sent with the
bridge's master pass. urllib.parse.quote(aid) left "/" unescaped, so a caller
could add path segments. Now: the id must have the exact shape the bridge
mints ("apr_" + secrets.token_urlsafe(24), bridge/approval_gate.py), the door
must have stored that approval itself, and it is encoded with no safe
characters. A failing value is answered exactly as the bridge answers an
unknown id: 200 {"status": "expired"}; and nothing is sent to the bridge.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import urllib.parse

import pytest
from gemini_bridge import oauth


@pytest.fixture
def spy(tmp_path, monkeypatch):
    (tmp_path / "approvals").mkdir()
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
    calls: list[tuple[str, str]] = []

    async def fake_bridge_call(method, path, json_body=None):
        calls.append((method, path))
        return {"status": "pending", "poll_interval_seconds": 5}

    monkeypatch.setattr(oauth, "_bridge_call", fake_bridge_call)
    return calls


def _poll(aid) -> tuple[int, dict]:
    q = urllib.parse.urlencode({"approval_id": aid}) if aid is not None else ""
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/gemini/oauth/authorize/status",
        "query_string": q.encode(),
        "headers": [],
        "client": ("127.0.0.1", 1),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    asyncio.run(oauth.handle_gemini_oauth_authorize_status(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], json.loads(body)


def _minted() -> str:
    return "apr_" + secrets.token_urlsafe(24)


BAD = [
    "apr_x/../../api/call",
    "../api/call",
    "apr_" + "a" * 28 + "/abc",
    "apr_%2f" + "a" * 29,
    "apr_" + "a" * 31 + "\x00",
    "apr_" + "a" * 5000,
    "aid-" + "a" * 28,
    "apr_" + "a" * 31,  # one short
    "/",
    "%2F",
]


@pytest.mark.parametrize("value", BAD, ids=[f"bad{i}" for i in range(len(BAD))])
def test_a_value_of_the_wrong_shape_is_unknown_and_never_forwarded(spy, value):
    status, body = _poll(value)
    assert (status, body) == (200, {"status": "expired"})
    assert spy == []


def test_a_right_shaped_id_this_door_never_stored_is_unknown_and_never_forwarded(spy):
    status, body = _poll(_minted())
    assert (status, body) == (200, {"status": "expired"})
    assert spy == []


def test_a_missing_id_is_still_a_400(spy):
    assert _poll(None)[0] == 400
    assert spy == []


def test_a_stored_id_still_polls_and_is_encoded_with_no_safe_characters(spy):
    aid = _minted()
    oauth._save_approval(aid, {"aid": aid, "binding": "x"})
    status, body = _poll(aid)
    assert status == 200 and body["status"] == "pending"
    assert spy == [("GET", "/api/approval/status/" + urllib.parse.quote(aid, safe=""))]


def test_the_authorize_get_refuses_an_approval_id_of_the_wrong_shape_from_the_bridge(
    tmp_path, monkeypatch
):
    """The id the door stores comes from the bridge; one of an unexpected shape
    is not stored and the sign-in stops (fail closed)."""
    for name in ("approvals", "codes"):
        (tmp_path / name).mkdir(exist_ok=True)
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "clients.json")
    cb = "https://oauth-redirect.googleusercontent.com/r/x"
    oauth._save_clients({"gemini-c": {"client_id": "gemini-c", "redirect_uris": [cb]}})

    async def request(**kw):
        return {"approval_id": "../../weird", "code": kw["code"]}

    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": "gemini-c",
            "redirect_uri": cb,
            "code_challenge": "c" * 43,
            "code_challenge_method": "S256",
        }
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/gemini/oauth/authorize",
        "query_string": q.encode(),
        "headers": [],
        "client": ("127.0.0.1", 1),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    asyncio.run(oauth.handle_authorize(scope, receive, send))
    assert sent[0]["status"] == 503
    assert not list((tmp_path / "approvals").glob("*.json"))
