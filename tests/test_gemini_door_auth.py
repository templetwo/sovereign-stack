"""Sign-in at the Gemini door (TEST_LIST A1-A9).

House style of tests/test_claude_bridge_oauth.py: raw ASGI scopes, asyncio.run,
module storage monkeypatched into tmp_path, no network. The phone-tap bridge
calls are stubbed per case, EXCEPT in the A4 tests that run with no stub at
all: there the approval bridge address is a closed local port (9), so the real
loopback call fails, and the door must mint nothing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import re
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from claude_bridge import oauth as claude_oauth
from gemini_bridge import mcp_http, oauth

REPO = Path(__file__).resolve().parent.parent
G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"
AG_CALLBACK = "https://antigravity.google/oauth-callback"
C_CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def _scope(method="GET", path="/gemini/oauth/authorize", query="", headers=None):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": headers or [],
        "client": ("127.0.0.1", 5000),
    }


def _run(handler, scope, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent


def _status(sent):
    return sent[0]["status"]


def _body(sent) -> bytes:
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _form(d: dict) -> bytes:
    return urllib.parse.urlencode(d).encode()


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def _isolate(mod, tmp_path, monkeypatch, tag):
    base = tmp_path / tag
    for name in ("codes", "tokens", "refresh", "approvals"):
        (base / name).mkdir(parents=True)
    monkeypatch.setattr(mod, "_CODES_DIR", base / "codes")
    monkeypatch.setattr(mod, "_TOKENS_DIR", base / "tokens")
    monkeypatch.setattr(mod, "_REFRESH_DIR", base / "refresh")
    monkeypatch.setattr(mod, "_APPROVALS_DIR", base / "approvals")
    monkeypatch.setattr(mod, "_CLIENTS_FILE", base / "oauth_clients.json")
    return base


def _stub_tap(mod, monkeypatch, *, approved=True, record=None):
    async def request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        if record is not None:
            record.append({"summary": summary, "audience": audience, "redirect_uri": redirect_uri})
        return {
            "approval_id": "apr_" + secrets.token_urlsafe(24),
            "code": code,
            "notification_sent": True,
        }

    async def confirm(aid):
        return {"approved": approved}

    async def status(aid):
        return {"status": "approved" if approved else "denied"}

    monkeypatch.setattr(mod, "_bridge_approval_request", request)
    monkeypatch.setattr(mod, "_bridge_approval_confirm", confirm)
    monkeypatch.setattr(mod, "_bridge_approval_status", status)


def _register(mod, client_id, callback):
    mod._save_clients(
        {
            client_id: {
                "client_id": client_id,
                "redirect_uris": [callback],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )


@pytest.fixture
def gemini(tmp_path, monkeypatch):
    base = _isolate(oauth, tmp_path, monkeypatch, "gemini")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
    _register(oauth, "gemini-test-client", G_CALLBACK)
    return base


def _authorize_get(mod, client_id, callback, challenge, method="S256", resource=""):
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": callback}
    if challenge:
        q["code_challenge"] = challenge
        q["code_challenge_method"] = method
    if resource:
        q["resource"] = resource
    path = "/gemini/oauth/authorize" if mod is oauth else "/claude/oauth/authorize"
    return _run(mod.handle_authorize, _scope(path=path, query=urllib.parse.urlencode(q)))


_AID = re.compile(rb'name="approval_id" value="([^"]*)"')
_REFRESH = re.compile(rb'http-equiv="refresh" content="0;url=([^"]*)"')


def _complete(mod, aid, client_id, callback, challenge, method="S256", resource=""):
    form = {
        "action": "approve",
        "approval_id": aid,
        "client_id": client_id,
        "redirect_uri": callback,
        "code_challenge": challenge,
        "code_challenge_method": method,
        "state": "st",
        "scope": "",
    }
    if resource:
        form["resource"] = resource
    return _run(mod.handle_authorize, _scope(method="POST"), _form(form))


def _code_from(sent) -> str:
    headers = dict(sent[0]["headers"])
    if b"location" in headers:
        loc = headers[b"location"].decode()
    else:
        # The Gemini door answers the approval form with a page whose meta
        # refresh carries the return address (first connection, P3).
        loc = html.unescape(_REFRESH.search(_body(sent)).group(1).decode())
    return urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)["code"][0]


def _sign_in(mod, client_id, callback):
    verifier, challenge = _pkce()
    sent = _authorize_get(mod, client_id, callback, challenge)
    assert _status(sent) == 200, _body(sent)
    aid = _AID.search(_body(sent)).group(1).decode()
    sent = _complete(mod, aid, client_id, callback, challenge)
    assert _status(sent) == (200 if mod is oauth else 302)
    code = _code_from(sent)
    sent = _run(
        mod.handle_token,
        _scope(method="POST", path="/x/oauth/token"),
        _form(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": callback,
                "client_id": client_id,
            }
        ),
    )
    assert _status(sent) == 200, _body(sent)
    return json.loads(_body(sent))


# ── A1 / A2: redirects ──────────────────────────────────────────────────────

ACCEPTED = [
    "https://oauth-redirect.googleusercontent.com/r/x",
    "https://oauth-redirect-sandbox.googleusercontent.com/r/app-id-sanitized-domain",
    "https://oauth-redirect-test.googleusercontent.com/a/x",
    "https://oauth-redirect.googleusercontent.com/a/x/y",
    AG_CALLBACK,
]
REFUSED = [
    "https://oauth-redirect.googleusercontent.com.evil.example/r/x",
    "https://oauth-redirect.googleusercontent.com:8443/r/x",
    "https://user@oauth-redirect.googleusercontent.com/r/x",
    "http://oauth-redirect.googleusercontent.com/r/x",
    "https://oauth-redirect.googleusercontent.com/x/r/",
    "https://antigravity.google/oauth-callback/../x",
    C_CALLBACK,
    "https://claude.com/api/mcp/auth_callback",
    "https://antigravity.google.com/oauth/callback",
    "https://oauth-redirect.googleusercontent.com./r/x",
    "https://OAUTH-REDIRECT.googleusercontent.com/r/x",
    "https://oauth-redirect.googleusercontent.com/r/../x",
    "https://oauth-redirect.googleusercontent.com/r/%2e%2e/x",
    "https://oauth-redirect.googleusercontent.com/r/x%2fy",
    "https://oauth-redirect.googleusercontent.com/r\\x",
    "https://oauth-redirect.googleusercontent.com/r/x#frag",
    "https://oauth-redirect.googleusercontent.com/r/x?q=1",
    "https://antigravity.google/oauth-callback?x=1",
    "https://oauth-redirect.googleusercontent.com/r/",
    "https://oauth-redirect.googleusercontent.com/r",
    "https://oauth-redirect.googleusercontent.com/rx/y",
    "https://evil.example/r/x",
    "https://oauth-redirect.googleusercontent.com/r/" + "a" * 600,
    "",
]


@pytest.mark.parametrize("uri", ACCEPTED)
def test_a1_google_and_antigravity_redirects_register(gemini, uri):
    sent = _run(
        oauth.handle_register,
        _scope(method="POST", path="/gemini/oauth/register"),
        json.dumps({"redirect_uris": [uri], "client_name": "Gemini"}).encode(),
    )
    assert _status(sent) == 201, _body(sent)
    assert json.loads(_body(sent))["client_id"].startswith("gemini-")


@pytest.mark.parametrize("uri", REFUSED)
def test_a2_every_other_redirect_is_refused(gemini, uri):
    assert oauth.redirect_uri_pinned(uri) is False
    sent = _run(
        oauth.handle_register,
        _scope(method="POST", path="/gemini/oauth/register"),
        json.dumps({"redirect_uris": [G_CALLBACK, uri]}).encode(),
    )
    assert _status(sent) == 400


def test_a2_the_matcher_never_compares_by_string_prefix():
    src = (REPO / "clients" / "gemini_bridge" / "oauth.py").read_text()
    body = src[src.index("def _google_redirect_ok") : src.index("def redirect_uri_pinned")]
    assert ".startswith(" not in body


# ── A3: PKCE ────────────────────────────────────────────────────────────────


def test_a3_authorize_refuses_missing_pkce(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, "")
    assert _status(sent) == 400 and b"PKCE" in _body(sent)


def test_a3_authorize_refuses_plain(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, "abc", method="plain")
    assert _status(sent) == 400 and b"S256" in _body(sent)


def test_a3_the_completing_post_refuses_plain(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    _v, challenge = _pkce()
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    aid = _AID.search(_body(sent)).group(1).decode()
    sent = _complete(oauth, aid, "gemini-test-client", G_CALLBACK, challenge, method="plain")
    assert _status(sent) == 400
    assert not list(oauth._CODES_DIR.glob("*.json"))


def test_a3_the_exchange_refuses_a_wrong_verifier(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    _v, challenge = _pkce()
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    aid = _AID.search(_body(sent)).group(1).decode()
    code = _code_from(_complete(oauth, aid, "gemini-test-client", G_CALLBACK, challenge))
    sent = _run(
        oauth.handle_token,
        _scope(method="POST", path="/gemini/oauth/token"),
        _form(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": "wrong",
                "redirect_uri": G_CALLBACK,
                "client_id": "gemini-test-client",
            }
        ),
    )
    assert _status(sent) == 400 and b"PKCE" in _body(sent)
    assert not list(oauth._TOKENS_DIR.glob("*.json"))


# ── A4: no tap, no code ─────────────────────────────────────────────────────


def test_a4_post_without_a_known_approval_mints_nothing(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    _v, challenge = _pkce()
    sent = _complete(oauth, "apr_" + "n" * 32, "gemini-test-client", G_CALLBACK, challenge)
    assert _status(sent) == 403
    assert not list(oauth._CODES_DIR.glob("*.json"))


def test_a4_an_unconfirmed_tap_mints_nothing(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch, approved=False)
    _v, challenge = _pkce()
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    aid = _AID.search(_body(sent)).group(1).decode()
    sent = _complete(oauth, aid, "gemini-test-client", G_CALLBACK, challenge)
    assert _status(sent) == 403
    assert not list(oauth._CODES_DIR.glob("*.json"))


def test_a4_with_no_stub_the_real_loopback_call_fails_closed(gemini, monkeypatch):
    """No fake approval anywhere: the approval bridge is a closed local port."""
    monkeypatch.setattr(oauth, "_DOOR_BASE_URL", "http://127.0.0.1:9")
    _v, challenge = _pkce()
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    assert _status(sent) == 503
    assert not list(oauth._APPROVALS_DIR.glob("*.json"))
    # Even a planted approval record cannot be redeemed: the confirm cannot be had.
    aid = "apr_" + "p" * 32
    oauth._save_approval(
        aid,
        {
            "binding": oauth._compute_binding(
                "gemini-test-client", G_CALLBACK, oauth.CANONICAL_RESOURCE, challenge
            )
        },
    )
    sent = _complete(oauth, aid, "gemini-test-client", G_CALLBACK, challenge)
    assert _status(sent) == 403
    assert not list(oauth._CODES_DIR.glob("*.json"))


def test_a4_with_no_bridge_credential_nothing_is_asked_or_minted(gemini, monkeypatch):
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "")
    _v, challenge = _pkce()
    sent = _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    assert _status(sent) == 503


def test_a4_the_only_code_mint_site_is_behind_the_confirmed_tap():
    src = (REPO / "clients" / "gemini_bridge" / "oauth.py").read_text()
    assert src.count("_save_code(code, code_data)") == 1
    post = src[src.index("async def _authorize_post") : src.index("_TERMINAL_STATUSES = ")]
    assert post.index('confirmation.get("approved") is not True') < post.index(
        "_save_code(code, code_data)"
    )


# ── A5: what the owner's phone is asked ─────────────────────────────────────


def test_a5_the_tap_request_names_the_gemini_door_and_its_audience(gemini, monkeypatch):
    seen: list[dict] = []
    _stub_tap(oauth, monkeypatch, record=seen)
    _v, challenge = _pkce()
    _authorize_get(oauth, "gemini-test-client", G_CALLBACK, challenge)
    assert seen and seen[0]["audience"] == "https://stack.templetwo.com/gemini/mcp"
    assert seen[0]["summary"].startswith("Approve Gemini door")


# ── A6: refresh without rotation ────────────────────────────────────────────


def test_a6_refresh_returns_the_same_refresh_token_and_extends_it(gemini, monkeypatch):
    _stub_tap(oauth, monkeypatch)
    tokens = _sign_in(oauth, "gemini-test-client", G_CALLBACK)
    rt = tokens["refresh_token"]
    path = oauth._token_path("refresh", rt)
    first_expiry = json.loads(path.read_text())["expires_at"]
    # Age the record so a pushed-out expiry is visible.
    data = json.loads(path.read_text())
    data["expires_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    path.write_text(json.dumps(data))
    seen_access = {tokens["access_token"]}
    for _ in range(2):
        sent = _run(
            oauth.handle_token,
            _scope(method="POST", path="/gemini/oauth/token"),
            _form(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": rt,
                    "client_id": "gemini-test-client",
                }
            ),
        )
        assert _status(sent) == 200, _body(sent)
        body = json.loads(_body(sent))
        assert body["refresh_token"] == rt
        assert body["access_token"] not in seen_access
        seen_access.add(body["access_token"])
        assert oauth.load_valid_access(body["access_token"]) is not None
    assert datetime.fromisoformat(json.loads(path.read_text())["expires_at"]) > datetime.now(
        timezone.utc
    ) + timedelta(days=29)
    assert first_expiry
    # Revoke: the whole family goes, and the refresh fails after.
    sent = _run(
        oauth.handle_revoke,
        _scope(method="POST", path="/gemini/oauth/revoke"),
        _form({"token": rt}),
    )
    assert _status(sent) == 200
    assert all(oauth.load_valid_access(a) is None for a in seen_access)
    sent = _run(
        oauth.handle_token,
        _scope(method="POST", path="/gemini/oauth/token"),
        _form(
            {"grant_type": "refresh_token", "refresh_token": rt, "client_id": "gemini-test-client"}
        ),
    )
    assert _status(sent) == 400


def test_a6_the_metadata_advertises_what_the_door_does(gemini):
    meta = json.loads(_body(_run(oauth.handle_authorization_server_metadata, _scope())))
    assert meta["issuer"] == "https://stack.templetwo.com/gemini"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert "client_id_metadata_document_supported" not in meta


# ── A7: no other door's pass opens this one, and this one opens no other ────


def _gate(handler, path, token, method="POST"):
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(_scope(method=method, path=path, headers=headers), receive, send))
    return sent[0]["status"], dict(sent[0].get("headers", []))


@pytest.fixture
def all_doors(tmp_path, monkeypatch, gemini):
    from grok_bridge import oauth as grok_oauth
    from openai_bridge import oauth as openai_oauth

    _isolate(claude_oauth, tmp_path, monkeypatch, "claude")
    for mod, tag in ((openai_oauth, "openai"), (grok_oauth, "grok")):
        d = tmp_path / tag / "tokens"
        d.mkdir(parents=True)
        monkeypatch.setattr(mod, "_TOKENS_DIR", d)
    master = "master-" + secrets.token_hex(8)
    monkeypatch.setenv("BRIDGE_TOKEN", master)
    monkeypatch.delenv("GROK_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("GEMINI_BRIDGE_TOKEN", raising=False)
    tok = {}
    # Minted shapes: since the sign-in hardening the ChatGPT and Grok modules refuse a
    # presented pass that is not their minted shape (64 lowercase hex).
    tok["openai"] = secrets.token_hex(32)
    openai_oauth._save_token(
        tok["openai"],
        {
            "substrate": "chatgpt-openai-bridge",
            "client_id": "c",
            "issued_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    tok["grok"] = secrets.token_hex(32)
    grok_oauth._save_token(
        tok["grok"],
        {
            "substrate": "grok-xai",
            "client_id": "c",
            "issued_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    tok["claude"] = claude_oauth._mint_token_pair(
        "c", "native", claude_oauth.CANONICAL_RESOURCE, "fam"
    )["access_token"]
    tok["gemini"] = oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, "famg")[
        "access_token"
    ]
    tok["master"] = master
    # Positive controls: each pass really is valid at its own door.
    assert openai_oauth.is_valid_oauth_token(tok["openai"])
    assert grok_oauth.is_valid_oauth_token(tok["grok"])
    assert claude_oauth.load_valid_access(tok["claude"]) is not None
    assert oauth.load_valid_access(tok["gemini"]) is not None
    return tok


@pytest.mark.parametrize("which", ["openai", "grok", "claude", "master"])
def test_a7_other_passes_get_401_at_the_gemini_door(all_doors, which):
    status, headers = _gate(mcp_http.handle_gemini_mcp, "/gemini/mcp", all_doors[which])
    assert status == 401
    assert b"resource_metadata=" in headers[b"www-authenticate"]


def test_a7_a_gemini_pass_gets_401_at_the_other_doors(all_doors):
    from claude_bridge import mcp_native
    from grok_bridge.mcp_filtered import handle_grok_sse

    from sovereign_stack import sse_server

    g = all_doors["gemini"]
    assert _gate(mcp_native.handle_claude_mcp, "/claude/mcp", g)[0] == 401
    assert _gate(handle_grok_sse, "/grok/sse", g, method="GET")[0] == 401
    assert _gate(sse_server.app, "/openai/sse", g, method="GET")[0] == 401


def test_a7_a_gemini_pass_with_a_rewritten_audience_gets_401(all_doors):
    path = oauth._token_path("access", all_doors["gemini"])
    data = json.loads(path.read_text())
    data["audience"] = "https://stack.templetwo.com/claude/mcp"
    path.write_text(json.dumps(data))
    assert _gate(mcp_http.handle_gemini_mcp, "/gemini/mcp", all_doors["gemini"])[0] == 401


def test_a7_a_static_gemini_env_value_is_not_a_door_key(all_doors, monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_TOKEN", "static-value-xyz")
    assert _gate(mcp_http.handle_gemini_mcp, "/gemini/mcp", "static-value-xyz")[0] == 401


def test_a7_no_pass_at_all_gets_401_with_the_discovery_pointer(gemini):
    status, headers = _gate(mcp_http.handle_gemini_mcp, "/gemini/mcp", "")
    assert status == 401
    assert (
        b'resource_metadata="https://stack.templetwo.com/.well-known/oauth-protected-resource/gemini/mcp"'
        in headers[b"www-authenticate"]
    )


# ── A8: the fork's security behaviour equals the Claude module's ────────────


def _parity_case(mod, case, monkeypatch, tmp_path, tag):
    _isolate(mod, tmp_path, monkeypatch, tag)
    monkeypatch.setattr(mod, "_BRIDGE_TOKEN", "dummy-loopback-value")
    callback = G_CALLBACK if mod is oauth else C_CALLBACK
    client = "client-" + tag
    _register(mod, client, callback)
    _stub_tap(mod, monkeypatch, approved=(case != "unconfirmed_tap"))
    verifier, challenge = _pkce()
    if case == "missing_pkce":
        return _status(_authorize_get(mod, client, callback, ""))
    if case == "plain_pkce":
        return _status(_authorize_get(mod, client, callback, challenge, method="plain"))
    if case == "foreign_resource":
        return _status(
            _authorize_get(mod, client, callback, challenge, resource="https://evil.example/mcp")
        )
    if case == "unknown_client":
        return _status(_authorize_get(mod, "nobody", callback, challenge))
    if case == "unknown_approval":
        return _status(_complete(mod, "apr_" + "x" * 32, client, callback, challenge))
    sent = _authorize_get(mod, client, callback, challenge)
    aid = _AID.search(_body(sent)).group(1).decode()
    if case == "binding_mismatch":
        return _status(_complete(mod, aid, client, callback, _pkce()[1]))
    if case == "unconfirmed_tap":
        return _status(_complete(mod, aid, client, callback, challenge))
    code = _code_from(_complete(mod, aid, client, callback, challenge))
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": callback,
        "client_id": client,
    }
    if case == "client_mismatch":
        form["client_id"] = "other"
    elif case == "redirect_mismatch":
        form["redirect_uri"] = callback + "x"
    elif case == "wrong_verifier":
        form["code_verifier"] = "nope"
    elif case == "code_expired":
        p = mod._CODES_DIR / f"{code}.json"
        d = json.loads(p.read_text())
        d["issued_at"] = (
            datetime.now(timezone.utc) - timedelta(seconds=mod.CODE_TTL_SECONDS + 5)
        ).isoformat()
        p.write_text(json.dumps(d))
    statuses = [_status(_run(mod.handle_token, _scope(method="POST", path="/t"), _form(form)))]
    if case == "code_reuse":
        statuses.append(
            _status(_run(mod.handle_token, _scope(method="POST", path="/t"), _form(form)))
        )
    return statuses


PARITY_CASES = [
    "missing_pkce",
    "plain_pkce",
    "foreign_resource",
    "unknown_client",
    "unknown_approval",
    "binding_mismatch",
    "unconfirmed_tap",
    "client_mismatch",
    "redirect_mismatch",
    "wrong_verifier",
    "code_expired",
    "code_reuse",
]


@pytest.mark.parametrize("case", PARITY_CASES)
def test_a8_the_fork_refuses_exactly_what_the_claude_door_refuses(case, monkeypatch, tmp_path):
    g = _parity_case(oauth, case, monkeypatch, tmp_path, "g")
    c = _parity_case(claude_oauth, case, monkeypatch, tmp_path, "c")
    assert g == c, (case, g, c)
    expected_ok = {"code_reuse": [200, 400]}
    if case in expected_ok:
        assert g == expected_ok[case]
    else:
        assert (g if isinstance(g, int) else g[0]) in (400, 403), (case, g)


# The fork differs from the Claude module ON PURPOSE in these places, measured
# against the Claude module as it is in this release (the sign-in hardening);
# they are not compared above, and each is held by its own tests.
#
# NO LONGER A DIFFERENCE since the sign-in hardening: presented values. Both modules now
# check a presented code, access pass and refresh pass for the exact minted
# shape before any path is built, and keep a built path inside its folder
# (test_a8_presented_values_are_now_the_same_rule_as_the_claude_module). What
# remains there is door identity only: the refresh prefix ("gbr_" here,
# "cbr_" there).
DELIBERATE_DIFFERENCES = {
    "no refresh rotation (Google's requirement)": "test_a6_refresh_returns_the_same_refresh_token_and_extends_it",
    "Google redirect family by parsed host and path, no loopback": "test_a2_every_other_redirect_is_refused",
    "no seat memory (R6) on a family": "the fork has no remember_family_seat",
    # The Claude module (after the sign-in hardening) accepts any id of the bridge's character
    # class up to 64 characters and forwards it to the bridge, stored or not,
    # because its existing tests present ids such as "aid-x" (its own xfail
    # notes in tests/test_signin_approval_status_loopback.py). The fork asks for
    # the exact "apr_" + 32 shape the bridge mints AND that this door stored the
    # id (build ruling of 2026-12-07). Both encode with no safe characters.
    "approval ids: the bridge's exact shape and stored by this door, not only the character class": "test_a8_the_approval_id_rule_is_stricter_than_the_claude_modules",
    # First connection (2026-12-07): two more, each held by its own test file.
    "the client id may come in a Basic header at exchange, refresh and revoke": "tests/test_gemini_door_fc_p1_basic_client_id.py",
    "the approval form answers with a meta-refresh page, not a 302": "tests/test_gemini_door_fc_p3_handoff_page.py",
    # Tidy 1, T1c (2026-12-07): two more.
    "an ended family is marked, and the mark is checked at every use and after a refresh's save": "tests/test_gemini_door_family_ended.py",
    "a record with no family id is refused, and none can be minted": "tests/test_gemini_door_family_ended.py",
}


def test_a8_the_deliberate_differences_are_named_and_held():
    assert not hasattr(oauth, "remember_family_seat")
    assert hasattr(oauth, "_valid_presented")
    assert (REPO / "tests" / "test_gemini_door_presented_values.py").exists()
    assert hasattr(oauth, "_valid_approval_id")
    assert (REPO / "tests" / "test_gemini_door_approval_status.py").exists()
    names = set(globals())
    for where in DELIBERATE_DIFFERENCES.values():
        if where.startswith("test_"):
            assert where in names, where


def test_a8_presented_values_are_now_the_same_rule_as_the_claude_module():
    """Not a difference any more (the sign-in hardening): the same shapes for code and access
    pass, the refresh shape differing only in its prefix, and the same answers
    for presented values that try to choose a file."""
    assert claude_oauth._CODE_SHAPE.pattern == oauth._PRESENTED_SHAPES["code"].pattern
    assert claude_oauth._ACCESS_SHAPE.pattern == oauth._PRESENTED_SHAPES["access"].pattern
    assert claude_oauth._REFRESH_SHAPE.pattern.replace("cbr_", "gbr_") == (
        oauth._PRESENTED_SHAPES["refresh"].pattern
    )
    for bad in ("../x", "/etc/passwd", "a" * 42 + "/", "a" * 44, "", None, 7, "a" * 43 + "\n"):
        assert claude_oauth._token_path("access", bad) is None
        assert oauth._token_path("access", bad) is None
        assert claude_oauth._load_code(bad) is None
        assert oauth._load_code(bad) is None


def test_a8_the_approval_id_rule_is_stricter_than_the_claude_modules():
    minted = "apr_" + "A" * 32
    for aid in ("aid-x", "aid-42", "apr_" + "A" * 31, "A" * 64):
        assert claude_oauth._approval_id_segment_ok(aid), aid
        assert not oauth._valid_approval_id(aid), aid
    for aid in ("../x", "apr_/x", "a%2Fb", "a.b", "", None, "A" * 65):
        assert not claude_oauth._approval_id_segment_ok(aid), aid
        assert not oauth._valid_approval_id(aid), aid
    assert claude_oauth._approval_id_segment_ok(minted) and oauth._valid_approval_id(minted)
