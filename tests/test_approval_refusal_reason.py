"""When a phone approval cannot start, the Stack's log names the setting that is
missing, and the page shown to the caller does not (2026-12-22).

The bridge's answers are made up here in the shapes it sends; that it really
sends them is held by bridge/tests/test_approval_refusal_shapes.py.
"""

from __future__ import annotations

import asyncio
import logging
import urllib.parse

import httpx
import pytest
from claude_bridge import oauth as claude_oauth
from gemini_bridge import oauth as gemini_oauth

DOORS = {
    "claude": (claude_oauth, "https://claude.ai/api/mcp/auth_callback"),
    "gemini": (gemini_oauth, "https://oauth-redirect.googleusercontent.com/r/made-up"),
}
PAGE = (
    "Authorization is unavailable: the phone-tap approval service could not be "
    "reached. No connector can be authorized until it is. The owner of this Stack "
    "can read the reason in its log."
)
# cause -> (what the bridge answers, what the owner's log line must contain)
ANSWERS = {
    "no public address": (
        (503, {"detail": "words", "failure_class": "no_public_address"}),
        "PUBLIC_BASE_URL is not set",
    ),
    "no approval secret": ((404, {"detail": "Not found"}), "ARRIVAL_DECIDE_SECRET is not set"),
    "keys differ": ((401, {"detail": "words"}), "did not accept this Stack's BRIDGE_TOKEN"),
    "limit": ((429, {"detail": "words"}), "limit on approval requests"),
    "unknown": ((500, {"detail": "made-up words"}), "gave no reason this door knows"),
    "not json": ((502, None), "gave no reason this door knows"),
}


@pytest.fixture(params=sorted(DOORS))
def door(request, monkeypatch, tmp_path):
    oauth, callback = DOORS[request.param]
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "clients.json")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path)
    oauth._save_clients({"made-up-client": {"redirect_uris": [callback]}})
    return oauth, callback


def _open_sign_in_page(oauth, callback, caplog) -> tuple[int, str, str]:
    """(status, the page, the door's own log lines)"""
    query = {
        "response_type": "code",
        "client_id": "made-up-client",
        "redirect_uri": callback,
        "code_challenge": "c" * 43,
        "code_challenge_method": "S256",
    }
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/oauth/authorize",
        "query_string": urllib.parse.urlencode(query).encode(),
        "headers": [],
        "client": ("127.0.0.1", 5000),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    with caplog.at_level(logging.WARNING, logger=oauth.logger.name):
        asyncio.run(oauth.handle_authorize(scope, receive, send))
    page = b"".join(m.get("body", b"") for m in sent[1:]).decode()
    said = "\n".join(r.getMessage() for r in caplog.records if r.name == oauth.logger.name)
    return sent[0]["status"], page, said


def _bridge_answers(monkeypatch, oauth, handler) -> None:
    real_client = httpx.AsyncClient
    # Any value that is not empty gets the door as far as asking the bridge.
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", True)
    monkeypatch.setattr(
        oauth.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )


@pytest.mark.parametrize("cause", sorted(ANSWERS))
def test_the_log_names_the_cause_and_the_page_does_not(door, cause, monkeypatch, caplog):
    oauth, callback = door
    (code, body), words = ANSWERS[cause]

    def answer(_request):
        return (
            httpx.Response(code, text="<html>") if body is None else httpx.Response(code, json=body)
        )

    _bridge_answers(monkeypatch, oauth, answer)
    status, page, said = _open_sign_in_page(oauth, callback, caplog)
    assert words in said
    assert (status, page) == (503, PAGE)
    assert "made-up words" not in said  # the bridge's own text is never copied


def test_a_bridge_that_is_down_is_named_in_the_log(door, monkeypatch, caplog):
    def refuse(_request):
        raise httpx.ConnectError("connection refused")

    oauth, callback = door
    _bridge_answers(monkeypatch, oauth, refuse)
    status, page, said = _open_sign_in_page(oauth, callback, caplog)
    assert "the bridge did not answer; check that it is running" in said
    assert (status, page) == (503, PAGE)


def test_a_stack_started_without_its_key_is_named_in_the_log(door, monkeypatch, caplog):
    oauth, callback = door
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "")
    status, page, said = _open_sign_in_page(oauth, callback, caplog)
    assert "BRIDGE_TOKEN is not set in the environment this Stack was started with" in said
    assert (status, page) == (503, PAGE)
