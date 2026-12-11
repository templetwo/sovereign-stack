"""Shared helpers for the Gemini door's first-connection tests (P1 to P5 of
the first-connection fix, 2026-12-07). Not collected by pytest.

Raw ASGI scopes, asyncio.run, module storage moved into tmp_path, the phone-tap
bridge stubbed, no network. The sign-in walk reads the issued code from the
door's own code store (one file per code), not from the answer to the approval
form, so the same walk serves before and after P3 changes that answer.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import urllib.parse

from gemini_bridge import oauth

G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"
CLIENT = "gemini-test-client"
AID_RE = re.compile(rb'name="approval_id" value="([^"]*)"')


def scope(method="POST", path="/gemini/oauth/token", query="", headers=None):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": headers or [],
        "client": ("127.0.0.1", 5000),
    }


def run(handler, sc, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(sc, receive, send))
    return sent


def status(sent):
    return sent[0]["status"]


def headers(sent) -> dict:
    return dict(sent[0]["headers"])


def body(sent) -> bytes:
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def form(d: dict) -> bytes:
    return urllib.parse.urlencode(d).encode()


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def basic(user: str, password: str = "") -> tuple[bytes, bytes]:
    raw = f"{user}:{password}".encode()
    return (b"authorization", b"Basic " + base64.b64encode(raw))


def isolate(tmp_path, monkeypatch):
    base = tmp_path / "gemini"
    for name in ("codes", "tokens", "refresh", "approvals"):
        (base / name).mkdir(parents=True)
    monkeypatch.setattr(oauth, "_CODES_DIR", base / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", base / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", base / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", base / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", base / "oauth_clients.json")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")

    async def request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        return {
            "approval_id": "apr_" + secrets.token_urlsafe(24),
            "code": code,
            "notification_sent": True,
        }

    async def confirm(aid):
        return {"approved": True}

    async def status_(aid):
        return {"status": "approved"}

    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    monkeypatch.setattr(oauth, "_bridge_approval_confirm", confirm)
    monkeypatch.setattr(oauth, "_bridge_approval_status", status_)
    oauth._save_clients(
        {
            CLIENT: {
                "client_id": CLIENT,
                "redirect_uris": [G_CALLBACK],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )
    return base


def authorize_get(challenge, state=""):
    q = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": G_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if state:
        q["state"] = state
    sent = run(
        oauth.handle_authorize,
        scope(method="GET", path="/gemini/oauth/authorize", query=urllib.parse.urlencode(q)),
    )
    assert status(sent) == 200
    return AID_RE.search(body(sent)).group(1).decode()


def approve(aid, challenge, state="st", action="approve", redirect_uri=G_CALLBACK):
    f = {
        "action": action,
        "approval_id": aid,
        "client_id": CLIENT,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": "",
    }
    return run(
        oauth.handle_authorize, scope(method="POST", path="/gemini/oauth/authorize"), form(f)
    )


def issued_code(base) -> str:
    """The one code in the door's code store (the walk mints exactly one)."""
    files = list((base / "codes").glob("*.json"))
    assert len(files) == 1, len(files)
    return files[0].name[: -len(".json")]


def sign_in_to_code(base, state="st"):
    """Walk the tap and the approval form; return (verifier, code, answer)."""
    verifier, challenge = pkce()
    aid = authorize_get(challenge, state=state)
    sent = approve(aid, challenge, state=state)
    return verifier, issued_code(base), sent


def exchange(code, verifier, *, body_client=CLIENT, hdrs=None):
    f = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": G_CALLBACK,
    }
    if body_client is not None:
        f["client_id"] = body_client
    return run(oauth.handle_token, scope(headers=hdrs or []), form(f))


def refresh(refresh_token, *, body_client=CLIENT, hdrs=None):
    f = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if body_client is not None:
        f["client_id"] = body_client
    return run(oauth.handle_token, scope(headers=hdrs or []), form(f))


def tokens_for(base):
    verifier, code, _ = sign_in_to_code(base)
    sent = exchange(code, verifier)
    assert status(sent) == 200
    return json.loads(body(sent))
