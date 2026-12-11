"""A value presented by a caller can never change which bridge route a loopback
call reaches (claude.ai door, public approval-status route).

GET /claude/oauth/authorize/status takes `approval_id` from the query and the
module puts it into the path of a loopback GET to the bridge, sent with the
bridge's master pass. On the old code `urllib.parse.quote(aid)` left "/"
unescaped and let "." and ".." through, so the caller's value could add or
climb path segments.

What these tests hold: a value outside the bridge's own character class for an
approval id (`"apr_" + secrets.token_urlsafe(24)`: letters, digits, "-" and
"_"), or longer than the module allows, makes NO loopback call and is answered
the way the bridge answers an unknown id today (200, status "expired"). A value
that passes is encoded with no safe characters, so it is exactly one path
segment.

Two narrower checks HQ asked for are NOT made, because existing tests (which
may not be edited in this change) present ids of another shape ("aid-x",
"aid-42", "aid-" + token_urlsafe(12)) and expect them to reach the bridge
stub: (a) the exact bridge shape "apr_" + 32 characters, and (b) forwarding
only an id this module stored. They are written below as strict expected
failures, so the day either is built they turn red and must be promoted.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import urllib.parse
from pathlib import Path

import pytest
from claude_bridge import oauth

_REPO = Path(__file__).resolve().parents[1]


def test_module_loads_from_this_tree():
    assert Path(oauth.__file__).resolve().is_relative_to(_REPO), oauth.__file__


@pytest.fixture
def loopback(tmp_path, monkeypatch):
    approvals = tmp_path / "approvals"
    approvals.mkdir()
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", approvals)
    calls: list[tuple] = []

    async def _recorder(method, path, json_body=None):
        calls.append((method, path, json_body))
        return {"status": "pending", "poll_interval_seconds": 5}

    monkeypatch.setattr(oauth, "_bridge_call", _recorder)
    return calls


def _poll_raw_query(query: str):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/claude/oauth/authorize/status",
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 1),
    }
    asyncio.run(oauth.handle_claude_oauth_authorize_status(scope, receive, send))
    status = next(m for m in sent if m["type"] == "http.response.start")["status"]
    body = json.loads(
        b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )
    return status, body


def _poll(aid: str):
    return _poll_raw_query(urllib.parse.urlencode({"approval_id": aid}))


_ROUTE_CHANGERS = [
    ("slash", "apr_abc/../../admin/tokens"),
    ("slash_only", "apr_abc/x"),
    ("parent_segment", ".."),
    ("dot_segment", "."),
    ("encoded_slash", "apr_abc%2F..%2Fadmin"),
    ("encoded_dot", "%2e%2e"),
    ("nul", "apr_abc\x00"),
    ("too_long", "apr_" + "a" * 5000),
    ("query", "apr_abc?x=1"),
    ("fragment", "apr_abc#x"),
    ("backslash", "apr_abc\\..\\admin"),
    ("space", "apr abc"),
    ("non_ascii", "apr_é"),
]


@pytest.mark.parametrize("name, aid", _ROUTE_CHANGERS, ids=[n for n, _ in _ROUTE_CHANGERS])
def test_route_changing_value_makes_no_loopback_call(loopback, name, aid):
    status, body = _poll(aid)
    assert loopback == [], (name, loopback)
    assert status == 200
    assert body == {"status": "expired"}


@pytest.mark.parametrize("name, aid", _ROUTE_CHANGERS, ids=[n for n, _ in _ROUTE_CHANGERS])
def test_status_helper_itself_refuses_route_changing_value(loopback, name, aid):
    """Second line: the helper that builds the loopback path refuses on its own,
    whoever calls it, and answers as the bridge answers an unknown id."""
    result = asyncio.run(oauth._bridge_approval_status(aid))
    assert loopback == [], (name, loopback)
    assert result == {"status": "expired", "failure_class": "approval_expired"}


@pytest.mark.parametrize("value", [123, None, b"apr_abc", ["apr_abc"]])
def test_status_helper_refuses_non_string(loopback, value):
    result = asyncio.run(oauth._bridge_approval_status(value))
    assert loopback == []
    assert result == {"status": "expired", "failure_class": "approval_expired"}


def test_bridge_shaped_id_is_one_encoded_segment(loopback):
    aid = "apr_" + secrets.token_urlsafe(24)
    asyncio.run(oauth._bridge_approval_status(aid))
    assert loopback == [("GET", f"/api/approval/status/{aid}", None)]


def test_stored_id_still_polls_as_before(loopback):
    aid = "apr_" + secrets.token_urlsafe(24)
    oauth._save_approval(aid, {"aid": aid, "binding": "x"})
    status, body = _poll(aid)
    assert status == 200
    assert body == {"status": "pending", "poll_interval_seconds": 5}
    assert loopback == [("GET", f"/api/approval/status/{aid}", None)]


def test_confirm_never_puts_the_id_in_the_path(loopback):
    """The other place a presented id reaches the loopback: it travels in the
    JSON body to a fixed path, so it cannot choose the route."""
    weird = "../../admin/tokens"
    asyncio.run(oauth._bridge_approval_confirm(weird))
    assert loopback == [("POST", "/api/approval/confirm", {"approval_id": weird})]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Not built: forwarding only an id this module stored would break existing "
        "tests in tests/test_claude_bridge_oauth.py that poll unstored ids ('aid-x') "
        "and expect the bridge stub's answer (TestAuthorizeStatusEndpoint, six tests) "
        "and TestBridgeHelpers.test_status_uses_path_param / test_status_non_2xx_returns_none."
    ),
)
def test_right_shaped_id_never_stored_makes_no_call(loopback):
    aid = "apr_" + secrets.token_urlsafe(24)
    status, body = _poll(aid)
    assert loopback == []
    assert (status, body) == (200, {"status": "expired"})


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Not built: the exact bridge shape ('apr_' + 32) would refuse the ids the "
        "existing tests use ('aid-x', 'aid-42', 'aid-' + token_urlsafe(12))."
    ),
)
def test_id_not_in_exact_bridge_shape_makes_no_call(loopback):
    status, body = _poll("aid-x")
    assert loopback == []
    assert (status, body) == (200, {"status": "expired"})
