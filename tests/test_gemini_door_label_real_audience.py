"""The approval label at a real Gemini sign-in (round 1, F11, checked end to end).

door_label() now names the Gemini door only for the door's own address. This
holds that every audience the door actually stores and sends with its tap
request (for each form of `resource` the authorize step accepts) is that exact
address, so the owner's push still says "Gemini door". Raw ASGI, module
storage in tmp_path, the tap stubbed, no network.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import sys
import urllib.parse
from pathlib import Path

import pytest
from gemini_bridge import oauth

# approval_gate lives in the bridge folder, which an editable install of the
# Stack does not put on the path (the bridge suite does, from its own folder).
# This test reads its label function, so it puts that folder on the path itself.
_BRIDGE = str(Path(__file__).resolve().parent.parent / "bridge")
if _BRIDGE not in sys.path:
    sys.path.append(_BRIDGE)

import approval_gate as apg  # noqa: E402

G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"


def _run(handler, scope):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent


@pytest.fixture
def gemini(tmp_path, monkeypatch):
    for name in ("codes", "tokens", "refresh", "approvals"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(oauth, "_CODES_DIR", tmp_path / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tmp_path / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", tmp_path / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    oauth._save_clients(
        {
            "gemini-test-client": {
                "client_id": "gemini-test-client",
                "redirect_uris": [G_CALLBACK],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )
    recorded = []

    async def request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        recorded.append(audience)
        return {"approval_id": "apr_" + secrets.token_urlsafe(24), "code": code}

    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    return recorded


@pytest.mark.parametrize(
    "resource",
    [
        "",
        oauth.CANONICAL_RESOURCE,
        oauth.CANONICAL_RESOURCE + "/",
        oauth.CANONICAL_RESOURCE.upper().replace("/GEMINI/MCP", "/gemini/mcp"),
        oauth.CANONICAL_RESOURCE + "#x",
    ],
)
def test_every_audience_the_door_stores_is_labelled_gemini_door(gemini, resource):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    q = {
        "response_type": "code",
        "client_id": "gemini-test-client",
        "redirect_uri": G_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if resource:
        q["resource"] = resource
    sent = _run(
        oauth.handle_authorize,
        {
            "type": "http",
            "method": "GET",
            "path": "/gemini/oauth/authorize",
            "query_string": urllib.parse.urlencode(q).encode(),
            "headers": [],
            "client": ("127.0.0.1", 5000),
        },
    )
    if sent[0]["status"] != 200:
        assert gemini == []  # refused before any tap was asked for: nothing to label
        return
    [audience] = gemini
    assert audience == oauth.CANONICAL_RESOURCE
    assert apg.door_label(audience) == "Gemini door"
