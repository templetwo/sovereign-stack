"""P4 (first connection, 2026-12-07): HEAD /gemini/mcp is answered exactly as
GET is (401 with the same WWW-Authenticate when there is no pass; 405 with
Allow when there is one), with no body. Google's first probe was a HEAD and the
door answered 404. Through the SSE app's own router, as the routes test does,
because the 404 came from routing."""

from __future__ import annotations

import asyncio
import secrets

import pytest
from gemini_bridge import oauth

from sovereign_stack import sse_server
from tests import _gemini_fc_common as fc


def _call(method: str, path: str, headers=None):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 1),
        "server": ("t", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    sent = []
    done = False

    async def receive():
        nonlocal done
        if not done:
            done = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)

    asyncio.run(sse_server.app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], dict(start.get("headers", [])), data


@pytest.fixture
def base(tmp_path, monkeypatch):
    return fc.isolate(tmp_path, monkeypatch)


def test_head_with_no_pass_is_401_like_get_with_no_body():
    g_status, g_headers, g_body = _call("GET", "/gemini/mcp")
    h_status, h_headers, h_body = _call("HEAD", "/gemini/mcp")
    assert g_status == 401 and g_body  # GET carries a body
    assert h_status == 401
    assert h_headers[b"www-authenticate"] == g_headers[b"www-authenticate"]
    assert b"resource_metadata=" in h_headers[b"www-authenticate"]
    assert h_body == b""


def test_head_with_a_pass_is_405_like_get_with_no_body(base):
    pair = oauth._mint_token_pair(
        client_id=fc.CLIENT,
        scope=oauth.DEFAULT_SCOPE,
        audience=oauth.CANONICAL_RESOURCE,
        family_id=secrets.token_hex(16),
    )
    auth = [(b"authorization", b"Bearer " + pair["access_token"].encode())]
    g_status, g_headers, g_body = _call("GET", "/gemini/mcp", auth)
    h_status, h_headers, h_body = _call("HEAD", "/gemini/mcp", auth)
    assert g_status == 405 and g_body
    assert h_status == 405
    assert h_headers[b"allow"] == g_headers[b"allow"] == b"POST"
    assert h_body == b""


def test_head_is_not_404_any_more():
    status, _, _ = _call("HEAD", "/gemini/mcp")
    assert status != 404
