"""The OpenAI and Grok doors' sign-in is closed in the code, not only at the
tunnel (the hardening of 2026-12-18, HQ).

What this file holds the two older doors (clients/openai_bridge/oauth.py,
clients/grok_bridge/oauth.py) and their dispatch in sse_server.py to:

1. Sign-in is CLOSED unless the owner sets the door's switch to exactly
   "true" (OPENAI_BRIDGE_SIGNIN_OPEN, GROK_BRIDGE_SIGNIN_OPEN), read at request
   time. Closed: authorize GET and POST and register answer 404 with a fixed
   body, create nothing, write nothing, and log one line. A pass that already
   exists still authenticates. The token endpoint refuses to turn any stored
   code into a pass while closed. Either layer (handler, dispatch) is enough
   alone.
2. Open: an approval POST must carry the one-time value the GET handed out,
   for the same browser (cookie), unexpired and unused; the code is minted
   from what the server stored, never from the posted hidden fields.
3. spiral_inherit (it saves a fresh spiral over the house's) is not offered
   to, and is refused at, either door.
4. Bodies are capped (413), the OpenAI client registry is capped (429), the
   clients file is written atomically, and every folder is 0700 and every
   file 0600 even when it existed looser.

Everything runs on made-up data in tmp_path; conftest already points HOME
at a folder made for the run.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import stat
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from grok_bridge import oauth as grok_oauth
from openai_bridge import oauth as openai_oauth

_REPO = Path(__file__).resolve().parents[1]

CALLBACK = "https://chat.example/callback"
CLIENT = "walls-test-client"
CODE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
ACCESS_SHAPE = re.compile(r"[0-9a-f]{64}")

_DOORS = {
    "openai": SimpleNamespace(
        mod=openai_oauth,
        switch="OPENAI_BRIDGE_SIGNIN_OPEN",
        door_dir_attr="_OPENAI_DIR",
        prefix="/openai",
    ),
    "grok": SimpleNamespace(
        mod=grok_oauth,
        switch="GROK_BRIDGE_SIGNIN_OPEN",
        door_dir_attr="_GROK_DIR",
        prefix="/grok",
    ),
}


def test_modules_load_from_this_tree():
    for d in _DOORS.values():
        assert Path(d.mod.__file__).resolve().is_relative_to(_REPO), d.mod.__file__


# ── ASGI helpers ──────────────────────────────────────────────────────────────


def _scope(method="POST", path="/", query="", headers=None):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
    }


def _run(handler, scope, body=b"", chunks=None):
    sent = []
    queue = list(chunks) if chunks is not None else [body]

    async def receive():
        part = queue.pop(0) if queue else b""
        return {"type": "http.request", "body": part, "more_body": bool(queue)}

    async def send(message):
        sent.append(message)

    asyncio.run(handler(scope, receive, send))
    return sent


def _start(sent):
    return next(m for m in sent if m["type"] == "http.response.start")


def _status(sent):
    return _start(sent)["status"]


def _header(sent, name: bytes):
    for k, v in _start(sent)["headers"]:
        if k.lower() == name:
            return v.decode()
    return None


def _body(sent) -> bytes:
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _json(sent):
    return json.loads(_body(sent))


def _form(d: dict) -> bytes:
    return urllib.parse.urlencode(d).encode()


def _pkce_pair():
    import base64
    import hashlib

    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def _tree(root: Path) -> dict:
    """Every file under root with its bytes: the 'nothing was written' check."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ── Fixture: one door on made-up storage ─────────────────────────────────────


@pytest.fixture(params=sorted(_DOORS))
def door(request, tmp_path, monkeypatch):
    d = _DOORS[request.param]
    mod = d.mod
    root = tmp_path / "root" / f"{request.param}_bridge"
    oauth_dir = root / "oauth"
    codes, tokens = oauth_dir / "codes", oauth_dir / "tokens"
    codes.mkdir(parents=True)
    tokens.mkdir(parents=True)
    monkeypatch.setattr(mod, d.door_dir_attr, root)
    monkeypatch.setattr(mod, "_OAUTH_DIR", oauth_dir)
    monkeypatch.setattr(mod, "_CODES_DIR", codes)
    monkeypatch.setattr(mod, "_TOKENS_DIR", tokens)
    clients_file = root / "oauth_clients.json"
    clients_file.write_text(
        json.dumps({CLIENT: {"client_id": CLIENT, "redirect_uri_patterns": [CALLBACK]}})
    )
    monkeypatch.setattr(mod, "_CLIENTS_FILE", clients_file)
    # The pending-consent store is in memory; each test starts empty.
    if hasattr(mod, "_PENDING_CONSENTS"):
        monkeypatch.setattr(mod, "_PENDING_CONSENTS", {})
    # An existing pass, as the owner's own connector holds one.
    existing = secrets.token_hex(32)
    (tokens / f"{existing}.json").write_text(
        json.dumps(
            {
                "client_id": CLIENT,
                "substrate": mod.SUBSTRATE,
                "scope": "ring1",
                "issued_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    )
    monkeypatch.delenv(d.switch, raising=False)
    return SimpleNamespace(
        name=request.param,
        mod=mod,
        switch=d.switch,
        prefix=d.prefix,
        root=root,
        codes=codes,
        tokens=tokens,
        clients_file=clients_file,
        existing=existing,
    )


def _authorize_query(challenge, **extra):
    q = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "st-1",
        "scope": "ring1",
    }
    q.update(extra)
    return urllib.parse.urlencode(q)


def _get_consent(door, challenge, **extra):
    """GET the consent page with the switch open; returns (sent, consent_id, cookie)."""
    sent = _run(
        door.mod.handle_authorize,
        _scope("GET", f"{door.prefix}/oauth/authorize", _authorize_query(challenge, **extra)),
    )
    assert _status(sent) == 200, _body(sent)
    html = _body(sent).decode()
    m = re.search(r'name="consent_id" value="([^"]+)"', html)
    assert m, "consent page carries no one-time value"
    set_cookie = _header(sent, b"set-cookie")
    assert set_cookie, "consent page sets no browser cookie"
    cookie = set_cookie.split(";", 1)[0]
    return sent, m.group(1), cookie


def _post_consent(door, form: dict, cookie: str | None):
    headers = [(b"content-type", b"application/x-www-form-urlencoded")]
    if cookie:
        headers.append((b"cookie", cookie.encode()))
    return _run(
        door.mod.handle_authorize,
        _scope("POST", f"{door.prefix}/oauth/authorize", headers=headers),
        _form(form),
    )


def _exchange(door, code, verifier):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": CALLBACK,
        "client_id": CLIENT,
    }
    return _run(door.mod.handle_token, _scope("POST", f"{door.prefix}/oauth/token"), _form(form))


def _approve_form(challenge, **extra):
    form = {
        "action": "approve",
        "client_id": CLIENT,
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "st-1",
        "scope": "ring1",
    }
    form.update(extra)
    return form


# ═════════════════════════════════════════════════════════════════════════════
# 1. CLOSED BY DEFAULT
# ═════════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("value", [None, "", "1", "TRUE", "True", "yes", " true", "true "])
def test_switch_is_closed_unless_exactly_true(door, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(door.switch, raising=False)
    else:
        monkeypatch.setenv(door.switch, value)
    assert door.mod.signin_open() is False
    monkeypatch.setenv(door.switch, "true")
    assert door.mod.signin_open() is True


def test_closed_authorize_get_is_404_and_writes_nothing(door, caplog):
    before = _tree(door.root.parent)
    _, challenge = _pkce_pair()
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _run(
            door.mod.handle_authorize,
            _scope("GET", f"{door.prefix}/oauth/authorize", _authorize_query(challenge)),
        )
    assert _status(sent) == 404
    assert _body(sent) == door.mod.CLOSED_BODY.encode()
    assert _header(sent, b"set-cookie") is None
    assert _tree(door.root.parent) == before
    assert getattr(door.mod, "_PENDING_CONSENTS", {}) == {}
    refusals = [r for r in caplog.records if "sign-in refused" in r.getMessage()]
    assert len(refusals) == 1, [r.getMessage() for r in caplog.records]


def test_closed_authorize_post_approve_is_404_and_mints_no_code(door, caplog):
    before = _tree(door.root.parent)
    _, challenge = _pkce_pair()
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _post_consent(door, _approve_form(challenge), cookie=None)
    assert _status(sent) == 404
    assert _body(sent) == door.mod.CLOSED_BODY.encode()
    assert _header(sent, b"location") is None
    assert list(door.codes.iterdir()) == []
    assert _tree(door.root.parent) == before
    assert len([r for r in caplog.records if "sign-in refused" in r.getMessage()]) == 1


def test_closed_authorize_post_deny_is_404_not_a_redirect(door):
    sent = _post_consent(
        door, {"action": "deny", "redirect_uri": "https://elsewhere.example/x"}, cookie=None
    )
    assert _status(sent) == 404
    assert _header(sent, b"location") is None


def test_closed_register_is_404_and_writes_nothing(tmp_path, monkeypatch, caplog):
    d = _DOORS["openai"]
    mod = d.mod
    root = tmp_path / "openai_bridge"
    root.mkdir()
    clients_file = root / "oauth_clients.json"
    monkeypatch.setattr(mod, "_CLIENTS_FILE", clients_file)
    monkeypatch.setattr(mod, "_OPENAI_DIR", root)
    monkeypatch.delenv(d.switch, raising=False)
    body = json.dumps({"redirect_uris": ["https://attacker.invalid/cb"]}).encode()
    with caplog.at_level(logging.WARNING, logger=mod.__name__):
        sent = _run(mod.handle_register, _scope("POST", "/openai/oauth/register"), body)
    assert _status(sent) == 404
    assert _body(sent) == mod.CLOSED_BODY.encode()
    assert not clients_file.exists()
    assert list(root.iterdir()) == []
    assert len([r for r in caplog.records if "sign-in refused" in r.getMessage()]) == 1


def test_closed_existing_pass_still_authenticates(door):
    assert door.mod.is_valid_oauth_token(door.existing) is True


def test_closed_token_endpoint_refuses_a_stored_code_and_issues_nothing(door, caplog):
    """A code that sits on disk (minted before the switch closed, or planted)
    must not become a pass while sign-in is closed."""
    verifier, challenge = _pkce_pair()
    code = secrets.token_urlsafe(32)
    (door.codes / f"{code}.json").write_text(
        json.dumps(
            {
                "client_id": CLIENT,
                "redirect_uri": CALLBACK,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "ring1",
                "issued_at": datetime.now(timezone.utc).isoformat(),
                "substrate": door.mod.SUBSTRATE,
            }
        )
    )
    tokens_before = sorted(os.listdir(door.tokens))
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _exchange(door, code, verifier)
    assert _status(sent) == 400
    assert _json(sent)["error"] == "invalid_grant"
    assert "closed" in _json(sent)["error_description"].lower()
    assert sorted(os.listdir(door.tokens)) == tokens_before
    assert not (door.codes / f"{code}.json").exists()  # still single use
    assert len([r for r in caplog.records if "sign-in refused" in r.getMessage()]) == 1


def test_closed_token_endpoint_unknown_code_answer_is_unchanged(door):
    sent = _exchange(door, secrets.token_urlsafe(32), "v")
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Authorization code not found"


# ── The dispatch layer alone ──────────────────────────────────────────────────


def _dispatch(path, method, body=b""):
    from sovereign_stack import sse_server

    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(sse_server.app(_scope(method, path), receive, send))
    return sent


_ROUTES = [
    ("openai", "/openai/oauth/authorize", "GET", "handle_openai_oauth_authorize"),
    ("openai", "/openai/oauth/authorize", "POST", "handle_openai_oauth_authorize"),
    ("openai", "/openai/oauth/register", "POST", "handle_openai_oauth_register"),
    ("grok", "/grok/oauth/authorize", "GET", "handle_grok_oauth_authorize"),
    ("grok", "/grok/oauth/authorize", "POST", "handle_grok_oauth_authorize"),
]


@pytest.mark.parametrize("door_name,path,method,attr", _ROUTES)
def test_dispatch_alone_does_not_route_to_closed_handlers(
    monkeypatch, door_name, path, method, attr
):
    from sovereign_stack import sse_server

    if door_name == "openai" and not sse_server._BRIDGE_ENABLED:
        pytest.skip("OpenAI door not loaded in this build")
    if door_name == "grok" and not sse_server._GROK_BRIDGE_ENABLED:
        pytest.skip("Grok door not loaded in this build")
    calls = []

    async def sentinel(scope, receive, send):
        calls.append(path)
        await send({"type": "http.response.start", "status": 299, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    # The handler is replaced by one that would answer: only the dispatch
    # condition can keep the request from it.
    monkeypatch.setattr(sse_server, attr, sentinel)
    switch = _DOORS[door_name].switch
    monkeypatch.delenv(switch, raising=False)
    sent = _dispatch(path, method)
    assert calls == []
    assert _status(sent) == 404
    monkeypatch.setenv(switch, "true")
    sent = _dispatch(path, method)
    assert calls == [path]
    assert _status(sent) == 299


def test_dispatch_still_routes_the_token_endpoint_when_closed(monkeypatch):
    from sovereign_stack import sse_server

    if not sse_server._BRIDGE_ENABLED:
        pytest.skip("OpenAI door not loaded in this build")
    calls = []

    async def sentinel(scope, receive, send):
        calls.append(1)
        await send({"type": "http.response.start", "status": 299, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    monkeypatch.setattr(sse_server, "handle_openai_oauth_token", sentinel)
    monkeypatch.delenv("OPENAI_BRIDGE_SIGNIN_OPEN", raising=False)
    sent = _dispatch("/openai/oauth/token", "POST")
    assert calls == [1] and _status(sent) == 299


# ═════════════════════════════════════════════════════════════════════════════
# 1b. OPEN: the approval is tied to a request the server issued
# ═════════════════════════════════════════════════════════════════════════════


@pytest.fixture
def open_door(door, monkeypatch):
    monkeypatch.setenv(door.switch, "true")
    return door


def test_open_full_flow_get_then_post_then_exchange(open_door):
    door = open_door
    verifier, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(sent) == 302, _body(sent)
    loc = urllib.parse.urlsplit(_header(sent, b"location"))
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == CALLBACK
    q = urllib.parse.parse_qs(loc.query)
    assert q["state"] == ["st-1"]
    code = q["code"][0]
    assert CODE_SHAPE.fullmatch(code)
    sent = _exchange(door, code, verifier)
    assert _status(sent) == 200, _body(sent)
    access = _json(sent)["access_token"]
    assert ACCESS_SHAPE.fullmatch(access)
    assert door.mod.is_valid_oauth_token(access) is True


def test_open_post_without_consent_id_mints_nothing(open_door):
    door = open_door
    _, challenge = _pkce_pair()
    sent = _post_consent(door, _approve_form(challenge), cookie=None)
    assert _status(sent) == 400
    assert _header(sent, b"location") is None
    assert list(door.codes.iterdir()) == []


def test_open_post_with_unknown_consent_id_mints_nothing(open_door):
    door = open_door
    _, challenge = _pkce_pair()
    sent = _post_consent(
        door, _approve_form(challenge, consent_id=secrets.token_urlsafe(32)), cookie="x=y"
    )
    assert _status(sent) == 400
    assert list(door.codes.iterdir()) == []


@pytest.mark.parametrize("cookie_case", ["missing", "wrong"])
def test_open_post_from_another_browser_mints_nothing(open_door, cookie_case):
    door = open_door
    _, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    name = cookie.split("=", 1)[0]
    bad = None if cookie_case == "missing" else f"{name}={secrets.token_urlsafe(32)}"
    sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, bad)
    assert _status(sent) == 400
    assert list(door.codes.iterdir()) == []
    # The one-time value is spent by the failed attempt: no retry with it.
    sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(sent) == 400
    assert list(door.codes.iterdir()) == []


def test_open_consent_id_is_single_use(open_door):
    door = open_door
    _, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    first = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(first) == 302
    second = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(second) == 400
    assert len(list(door.codes.iterdir())) == 1


def test_open_expired_consent_id_mints_nothing(open_door, monkeypatch):
    door = open_door
    _, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    later = datetime.now(timezone.utc) + timedelta(seconds=door.mod.CONSENT_TTL_SECONDS + 1)
    monkeypatch.setattr(door.mod, "_now", lambda: later)
    sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(sent) == 400
    assert list(door.codes.iterdir()) == []


def test_open_posted_fields_cannot_retarget_the_code(open_door):
    """The code is minted from what the GET stored. A redirect, challenge,
    client or scope posted beside the one-time value is ignored."""
    door = open_door
    verifier, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    _, other_challenge = _pkce_pair()
    sent = _post_consent(
        door,
        {
            "action": "approve",
            "consent_id": consent_id,
            "redirect_uri": "https://attacker.invalid/cb",
            "client_id": "someone-else",
            "code_challenge": other_challenge,
            "scope": "everything",
        },
        cookie,
    )
    assert _status(sent) == 302
    loc = _header(sent, b"location")
    assert loc.startswith(CALLBACK + "?")
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)["code"][0]
    stored = json.loads((door.codes / f"{code}.json").read_text())
    assert stored["client_id"] == CLIENT
    assert stored["redirect_uri"] == CALLBACK
    assert stored["code_challenge"] == challenge
    assert stored["scope"] == "ring1"


def test_open_deny_needs_the_one_time_value_and_redirects_only_to_the_stored_uri(open_door):
    door = open_door
    sent = _post_consent(
        door, {"action": "deny", "redirect_uri": "https://elsewhere.example/x"}, cookie=None
    )
    assert _status(sent) == 400
    assert _header(sent, b"location") is None
    _, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    sent = _post_consent(
        door,
        {"action": "deny", "consent_id": consent_id, "redirect_uri": "https://elsewhere.example/x"},
        cookie,
    )
    assert _status(sent) == 302
    loc = _header(sent, b"location")
    assert loc.startswith(CALLBACK + "?")
    assert "error=access_denied" in loc
    assert list(door.codes.iterdir()) == []


def _get_from(door, challenge, address, *, peer="127.0.0.1"):
    """One consent page load from a given address (tunnel header), or from a
    bare peer when address is None. Returns the response."""
    headers = [(b"cf-connecting-ip", address.encode())] if address else []
    scope = _scope("GET", f"{door.prefix}/oauth/authorize", _authorize_query(challenge), headers)
    scope["client"] = (peer, 40000)
    return _run(door.mod.handle_authorize, scope)


@pytest.fixture
def ticking_clock(monkeypatch):
    """A clock that moves one second per read, so 'oldest' is never a tie."""

    def install(mod):
        t = [datetime.now(timezone.utc)]

        def now():
            t[0] = t[0] + timedelta(seconds=1)
            return t[0]

        monkeypatch.setattr(mod, "_now", now)

    return install


def test_open_one_address_cannot_fill_the_store_for_others(open_door, caplog):
    """Review of the first build: a caller at its per-address bound is refused alone;
    another address still gets its page."""
    door = open_door
    _, challenge = _pkce_pair()
    bound = door.mod.MAX_PENDING_PER_ADDRESS
    assert bound < door.mod.MAX_PENDING_CONSENTS
    for _ in range(bound):
        assert _status(_get_from(door, challenge, "203.0.113.9")) == 200
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _get_from(door, challenge, "203.0.113.9")
    assert _status(sent) == 429
    assert "this address" in _body(sent).decode()
    assert any("limit per address reached" in r.getMessage() for r in caplog.records)
    assert len(door.mod._PENDING_CONSENTS) == bound
    # Someone else is not refused.
    assert _status(_get_from(door, challenge, "198.51.100.7")) == 200
    assert len(door.mod._PENDING_CONSENTS) == bound + 1


def test_open_per_address_bound_falls_back_to_the_peer_address(open_door):
    door = open_door
    _, challenge = _pkce_pair()
    for _ in range(door.mod.MAX_PENDING_PER_ADDRESS):
        assert _status(_get_from(door, challenge, None, peer="10.0.0.5")) == 200
    assert _status(_get_from(door, challenge, None, peer="10.0.0.5")) == 429
    assert _status(_get_from(door, challenge, None, peer="10.0.0.6")) == 200


def test_open_full_store_drops_the_oldest_and_admits_the_new(
    open_door, monkeypatch, caplog, ticking_clock
):
    door = open_door
    ticking_clock(door.mod)
    monkeypatch.setattr(door.mod, "MAX_PENDING_CONSENTS", 3)
    _, challenge = _pkce_pair()
    ids = []
    for i in range(3):
        assert _status(_get_from(door, challenge, f"192.0.2.{i}")) == 200
        ids.append(list(door.mod._PENDING_CONSENTS)[-1])
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _get_from(door, challenge, "192.0.2.50")
    assert _status(sent) == 200
    assert len(door.mod._PENDING_CONSENTS) == 3
    assert ids[0] not in door.mod._PENDING_CONSENTS
    assert ids[1] in door.mod._PENDING_CONSENTS and ids[2] in door.mod._PENDING_CONSENTS
    full = [
        r.getMessage() for r in caplog.records if "pending sign-in store full" in r.getMessage()
    ]
    assert len(full) == 1 and "3 of 3" in full[0]


def test_open_expired_consents_are_pruned_before_the_cap_refuses(open_door, monkeypatch):
    door = open_door
    monkeypatch.setattr(door.mod, "MAX_PENDING_CONSENTS", 1)
    _, challenge = _pkce_pair()
    _get_consent(door, challenge)
    later = datetime.now(timezone.utc) + timedelta(seconds=door.mod.CONSENT_TTL_SECONDS + 1)
    monkeypatch.setattr(door.mod, "_now", lambda: later)
    _get_consent(door, challenge)  # the expired one made room
    assert len(door.mod._PENDING_CONSENTS) == 1


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known gap, HQ 2026-12-18: with sign-in opened, an approval proves the "
        "consent page was shown in the same browser, not that the owner "
        "approved. Closing it needs the confirmation on the owner's phone that "
        "the Claude and Gemini doors use; that is the owner's decision, not "
        "this build."
    ),
)
def test_an_opened_sign_in_approval_is_not_an_owner_approval(open_door):
    door = open_door
    verifier, challenge = _pkce_pair()
    _, consent_id, cookie = _get_consent(door, challenge)
    sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
    assert _status(sent) != 302, "an opened sign-in was approved with no owner approval"


# ═════════════════════════════════════════════════════════════════════════════
# 2. spiral_inherit is not offered at, and is refused by, either door
# ═════════════════════════════════════════════════════════════════════════════


def test_spiral_inherit_is_not_in_either_doors_ring_1():
    from grok_bridge import rings as grok_rings
    from openai_bridge import interceptor as openai_interceptor

    assert "spiral_inherit" not in openai_interceptor.RING_1_TOOLS
    assert "spiral_inherit" not in grok_rings.RING_1_TOOLS
    assert openai_interceptor.is_ring_3("spiral_inherit")
    assert grok_rings.is_ring_3("spiral_inherit")


def test_openai_intercept_refuses_spiral_inherit():
    from openai_bridge.interceptor import intercept

    result = intercept("spiral_inherit", {}, source_instance="walls-test", dry_run=True)
    assert result.allowed is False
    assert result.ring == 3


def _call_tool_text(handler, name):
    out = asyncio.run(handler(name, {}))
    return "\n".join(getattr(c, "text", "") for c in out)


def test_openai_door_call_path_refuses_spiral_inherit(monkeypatch):
    from openai_bridge import mcp_filtered

    async def must_not_proxy(*a, **k):
        raise AssertionError("spiral_inherit reached the Ring 1 proxy")

    monkeypatch.setattr(mcp_filtered, "call_ring1_tool", must_not_proxy)
    text = _call_tool_text(mcp_filtered.handle_bridge_tool, "spiral_inherit")
    assert text.startswith("BLOCKED"), text
    assert "RETIRED" not in text


def test_grok_door_call_path_refuses_spiral_inherit(monkeypatch):
    from grok_bridge import mcp_filtered

    async def must_not_proxy(*a, **k):
        raise AssertionError("spiral_inherit reached the Ring 1 proxy")

    for attr in ("call_ring1_tool", "call_stack_tool"):
        if hasattr(mcp_filtered, attr):
            monkeypatch.setattr(mcp_filtered, attr, must_not_proxy)
    text = _call_tool_text(mcp_filtered.handle_bridge_tool, "spiral_inherit")
    assert text.startswith("BLOCKED"), text
    assert "RETIRED" not in text


def test_the_two_doors_no_longer_describe_spiral_inherit_as_stateless():
    for rel in ("clients/openai_bridge/tool_adapter.py", "clients/grok_bridge/tool_adapter.py"):
        assert "Does not write state" not in (_REPO / rel).read_text(), rel


# ═════════════════════════════════════════════════════════════════════════════
# 3. Body cap, client cap, atomic clients file
# ═════════════════════════════════════════════════════════════════════════════


def test_body_cap_is_far_above_the_largest_legitimate_body(door):
    """The largest legitimate body in the existing tests of these two doors is
    the token exchange, 242 bytes (tests/test_signin_presented_values.py). A
    realistic ChatGPT registration is under 1 KiB. The cap must leave room."""
    realistic_dcr = json.dumps(
        {
            "client_name": "ChatGPT MCP connector " + "x" * 200,
            "redirect_uris": [
                f"https://chatgpt.com/connector_platform_oauth_redirect/{i}" for i in range(8)
            ],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": "ring1",
        }
    ).encode()
    assert len(realistic_dcr) * 16 < door.mod.MAX_OAUTH_BODY_BYTES


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_token_body_is_413_and_writes_nothing(door, chunked, caplog):
    before = _tree(door.root.parent)
    big = b"grant_type=authorization_code&pad=" + b"a" * door.mod.MAX_OAUTH_BODY_BYTES
    chunks = [big[i : i + 4096] for i in range(0, len(big), 4096)] if chunked else None
    with caplog.at_level(logging.WARNING, logger=door.mod.__name__):
        sent = _run(
            door.mod.handle_token, _scope("POST", f"{door.prefix}/oauth/token"), big, chunks=chunks
        )
    assert _status(sent) == 413
    assert _tree(door.root.parent) == before
    assert any("body limit reached" in r.getMessage() for r in caplog.records)


def test_declared_oversized_body_is_refused_before_reading(door):
    reads = []

    async def receive():
        reads.append(1)
        return {"type": "http.request", "body": b"", "more_body": False}

    sent = []

    async def send(m):
        sent.append(m)

    scope = _scope(
        "POST",
        f"{door.prefix}/oauth/token",
        headers=[(b"content-length", str(door.mod.MAX_OAUTH_BODY_BYTES + 1).encode())],
    )
    asyncio.run(door.mod.handle_token(scope, receive, send))
    assert _status(sent) == 413
    assert reads == []


def test_oversized_authorize_post_is_413_when_open(open_door):
    door = open_door
    big = b"action=approve&pad=" + b"a" * door.mod.MAX_OAUTH_BODY_BYTES
    sent = _run(door.mod.handle_authorize, _scope("POST", f"{door.prefix}/oauth/authorize"), big)
    assert _status(sent) == 413
    assert list(door.codes.iterdir()) == []


@pytest.fixture
def open_openai_registry(tmp_path, monkeypatch):
    mod = openai_oauth
    root = tmp_path / "openai_bridge"
    root.mkdir()
    monkeypatch.setattr(mod, "_OPENAI_DIR", root)
    monkeypatch.setattr(mod, "_OAUTH_DIR", root / "oauth")
    monkeypatch.setattr(mod, "_CODES_DIR", root / "oauth" / "codes")
    monkeypatch.setattr(mod, "_TOKENS_DIR", root / "oauth" / "tokens")
    monkeypatch.setattr(mod, "_CLIENTS_FILE", root / "oauth_clients.json")
    monkeypatch.setenv("OPENAI_BRIDGE_SIGNIN_OPEN", "true")
    return SimpleNamespace(mod=mod, root=root, clients_file=root / "oauth_clients.json")


def _register(mod, uris=("https://chatgpt.com/cb",)):
    body = json.dumps({"redirect_uris": list(uris), "client_name": "t"}).encode()
    return _run(mod.handle_register, _scope("POST", "/openai/oauth/register"), body)


def test_open_register_works_and_file_is_private(open_openai_registry):
    reg = open_openai_registry
    sent = _register(reg.mod)
    assert _status(sent) == 201
    cid = _json(sent)["client_id"]
    assert cid in json.loads(reg.clients_file.read_text())
    assert stat.S_IMODE(reg.clients_file.stat().st_mode) == 0o600
    assert [p.name for p in reg.root.iterdir() if p.name.startswith(".")] == []


def _plant_pass(mod, client_id):
    token = secrets.token_hex(32)
    (mod._TOKENS_DIR).mkdir(parents=True, exist_ok=True)
    (mod._TOKENS_DIR / f"{token}.json").write_text(
        json.dumps({"client_id": client_id, "substrate": mod.SUBSTRATE, "issued_at": "x"})
    )
    return token


def test_full_registry_drops_the_oldest_client_without_a_pass(
    open_openai_registry, monkeypatch, caplog
):
    reg = open_openai_registry
    monkeypatch.setattr(reg.mod, "MAX_REGISTERED_CLIENTS", 3)
    ids = []
    for _ in range(3):
        sent = _register(reg.mod)
        assert _status(sent) == 201
        ids.append(_json(sent)["client_id"])
    # Make the order unambiguous, then give the oldest a pass.
    clients = json.loads(reg.clients_file.read_text())
    for n, cid in enumerate(ids):
        clients[cid]["client_id_issued_at"] = 1000 + n
    reg.mod._save_clients(clients)
    _plant_pass(reg.mod, ids[0])
    with caplog.at_level(logging.WARNING, logger=reg.mod.__name__):
        sent = _register(reg.mod)
    assert _status(sent) == 201
    after = json.loads(reg.clients_file.read_text())
    assert ids[0] in after  # holds a pass: never dropped
    assert ids[1] not in after  # oldest with no pass: dropped
    assert ids[2] in after and _json(sent)["client_id"] in after
    assert any(
        "client registry full" in r.getMessage() and ids[1] in r.getMessage()
        for r in caplog.records
    )


def test_full_registry_never_drops_a_client_holding_a_pass(
    open_openai_registry, monkeypatch, caplog
):
    reg = open_openai_registry
    monkeypatch.setattr(reg.mod, "MAX_REGISTERED_CLIENTS", 3)
    ids = [_json(_register(reg.mod))["client_id"] for _ in range(3)]
    for cid in ids:
        _plant_pass(reg.mod, cid)
    before = reg.clients_file.read_bytes()
    with caplog.at_level(logging.WARNING, logger=reg.mod.__name__):
        sent = _register(reg.mod)
    assert _status(sent) == 429
    assert "limit" in _json(sent)["error_description"].lower()
    assert reg.clients_file.read_bytes() == before
    assert any("client registry limit reached" in r.getMessage() for r in caplog.records)


def test_full_registry_never_drops_a_hand_entered_client(open_openai_registry, monkeypatch):
    reg = open_openai_registry
    monkeypatch.setattr(reg.mod, "MAX_REGISTERED_CLIENTS", 2)
    reg.mod._save_clients(
        {
            "owner-entered-a": {
                "client_id": "owner-entered-a",
                "redirect_uri_patterns": [CALLBACK],
            },
            "owner-entered-b": {
                "client_id": "owner-entered-b",
                "redirect_uri_patterns": [CALLBACK],
            },
        }
    )
    assert _status(_register(reg.mod)) == 429
    assert set(json.loads(reg.clients_file.read_text())) == {"owner-entered-a", "owner-entered-b"}


def test_unreadable_pass_file_means_nothing_is_dropped(open_openai_registry, monkeypatch):
    reg = open_openai_registry
    monkeypatch.setattr(reg.mod, "MAX_REGISTERED_CLIENTS", 2)
    ids = [_json(_register(reg.mod))["client_id"] for _ in range(2)]
    (reg.mod._TOKENS_DIR / f"{secrets.token_hex(32)}.json").write_text("not json")
    assert _status(_register(reg.mod)) == 429
    assert set(json.loads(reg.clients_file.read_text())) == set(ids)


def test_oversized_register_is_413(open_openai_registry):
    reg = open_openai_registry
    big = json.dumps({"redirect_uris": ["https://x.example/" + "a" * reg.mod.MAX_OAUTH_BODY_BYTES]})
    sent = _run(reg.mod.handle_register, _scope("POST", "/openai/oauth/register"), big.encode())
    assert _status(sent) == 413
    assert not reg.clients_file.exists()


def test_clients_file_write_is_atomic(open_openai_registry, monkeypatch):
    """A write that dies before the rename leaves the old file whole and no
    temporary file behind."""
    reg = open_openai_registry
    assert _status(_register(reg.mod)) == 201
    before = reg.clients_file.read_bytes()

    def boom(src, dst):
        raise OSError("disk went away")

    monkeypatch.setattr(reg.mod.os, "replace", boom)
    with pytest.raises(OSError):
        reg.mod._save_clients({"x": {"client_id": "x"}})
    assert reg.clients_file.read_bytes() == before
    assert sorted(p.name for p in reg.root.iterdir() if p.is_file()) == ["oauth_clients.json"]


def test_clients_file_write_goes_through_rename(open_openai_registry, monkeypatch):
    reg = open_openai_registry
    seen = []
    real = os.replace

    def spy(src, dst):
        seen.append((Path(src).parent, Path(dst)))
        return real(src, dst)

    monkeypatch.setattr(reg.mod.os, "replace", spy)
    reg.mod._save_clients({"a": {"client_id": "a"}})
    assert seen == [(reg.root, reg.clients_file)]


# ═════════════════════════════════════════════════════════════════════════════
# 4. Folders 0700, files 0600, even when they existed looser
# ═════════════════════════════════════════════════════════════════════════════


def test_modes_are_tightened_on_write(door, monkeypatch):
    old = os.umask(0o022)
    try:
        for p in (door.root, door.root / "oauth", door.codes, door.tokens):
            os.chmod(p, 0o755)
        loose_token = secrets.token_hex(32)
        loose = door.tokens / f"{loose_token}.json"
        loose.write_text("{}")
        os.chmod(loose, 0o644)
        os.chmod(door.clients_file, 0o644)

        door.mod._save_token(loose_token, {"substrate": door.mod.SUBSTRATE})
        code = secrets.token_urlsafe(32)
        door.mod._save_code(code, {"x": 1})

        for p in (door.root, door.root / "oauth", door.codes, door.tokens):
            assert stat.S_IMODE(p.stat().st_mode) == 0o700, p
        assert stat.S_IMODE(loose.stat().st_mode) == 0o600
        assert stat.S_IMODE((door.codes / f"{code}.json").stat().st_mode) == 0o600
        assert json.loads(loose.read_text()) == {"substrate": door.mod.SUBSTRATE}
    finally:
        os.umask(old)


def test_folders_are_made_private_when_missing(door, tmp_path, monkeypatch):
    old = os.umask(0o022)
    try:
        root = tmp_path / "fresh" / f"{door.name}_bridge"
        monkeypatch.setattr(door.mod, _DOORS[door.name].door_dir_attr, root)
        monkeypatch.setattr(door.mod, "_OAUTH_DIR", root / "oauth")
        monkeypatch.setattr(door.mod, "_CODES_DIR", root / "oauth" / "codes")
        monkeypatch.setattr(door.mod, "_TOKENS_DIR", root / "oauth" / "tokens")
        door.mod._save_token(secrets.token_hex(32), {"substrate": door.mod.SUBSTRATE})
        for p in (root, root / "oauth", root / "oauth" / "codes", root / "oauth" / "tokens"):
            assert stat.S_IMODE(p.stat().st_mode) == 0o700, p
    finally:
        os.umask(old)


def test_issued_pass_file_is_0600_under_umask_022(open_door):
    door = open_door
    old = os.umask(0o022)
    try:
        verifier, challenge = _pkce_pair()
        _, consent_id, cookie = _get_consent(door, challenge)
        sent = _post_consent(door, {"action": "approve", "consent_id": consent_id}, cookie)
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(_header(sent, b"location")).query)[
            "code"
        ][0]
        assert stat.S_IMODE((door.codes / f"{code}.json").stat().st_mode) == 0o600
        access = _json(_exchange(door, code, verifier))["access_token"]
        assert stat.S_IMODE((door.tokens / f"{access}.json").stat().st_mode) == 0o600
    finally:
        os.umask(old)
