"""A value presented by a caller can never choose a file (the three sign-in doors).

The invariant under test, for clients/claude_bridge/oauth.py,
clients/openai_bridge/oauth.py and clients/grok_bridge/oauth.py: a one-time
code, an access pass or a refresh pass that a caller presents can never cause a
file outside the module's own storage folder for that kind of value to be looked
for, read, written or removed. A value that does not have the exact shape the
module mints is answered as "not found" (the same refusal as for an unknown
value) BEFORE any path is built and before any filesystem call of any kind.

How it is shown: each test points the door's storage folders at a scratch
folder, plants a JSON record that WOULD be accepted if reached (one outside the
door's root, one in a sibling folder inside the door's own root), then presents
a value. A spy records every filesystem call under the scratch folder. After a
refused value: both planted files exist with the same bytes, and the spy saw no
call at all.

Shapes, from the minting lines:
  code     secrets.token_urlsafe(32)          43 of [A-Za-z0-9_-]
  access   secrets.token_hex(32)              64 of [0-9a-f]
  refresh  "cbr_" + secrets.token_urlsafe(32) (claude.ai door only)

Case that cannot fail on the old code, named here rather than hidden: the empty
string on the claude.ai access gate (`load_valid_access`, and the MCP route that
calls it) already returned early before any filesystem call.
"""

from __future__ import annotations

import asyncio
import base64
import builtins
import hashlib
import io
import json
import os
import re
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from claude_bridge import mcp_native
from claude_bridge import oauth as claude_oauth
from grok_bridge import oauth as grok_oauth
from openai_bridge import oauth as openai_oauth

_REPO = Path(__file__).resolve().parents[1]

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CLAUDE_CLIENT = "claude-presented-values-client"
OLD_CALLBACK = "https://chat.example/callback"
OLD_CLIENT = "presented-values-client"

CODE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
ACCESS_SHAPE = re.compile(r"[0-9a-f]{64}")
REFRESH_SHAPE = re.compile(r"cbr_[A-Za-z0-9_-]{43}")


# ── The modules under test are the ones in THIS tree ─────────────────────────


def test_modules_load_from_this_tree():
    for mod in (claude_oauth, openai_oauth, grok_oauth):
        assert Path(mod.__file__).resolve().is_relative_to(_REPO), mod.__file__


# ── Filesystem spy ────────────────────────────────────────────────────────────


def _as_text(p) -> str | None:
    if isinstance(p, int):
        return None
    try:
        p = os.fspath(p)
    except TypeError:
        return None
    if isinstance(p, bytes):
        p = p.decode("utf-8", "replace")
    return p


class _Spy:
    def __init__(self, root: Path):
        self.root = str(root)
        self.calls: list[tuple[str, str]] = []
        self.armed = False

    def note(self, op, p):
        if not self.armed:
            return
        text = _as_text(p)
        if text is not None and text.startswith(self.root):
            self.calls.append((op, text))


@pytest.fixture
def spy(tmp_path, monkeypatch):
    s = _Spy(tmp_path)

    def wrap(owner, name, op):
        original = getattr(owner, name)

        def recorder(*args, **kwargs):
            if args:
                s.note(op, args[0])
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, recorder)

    for owner, name in (
        (os, "stat"),
        (os, "lstat"),
        (os, "open"),
        (os, "unlink"),
        (os, "remove"),
        (os, "rmdir"),
        (os, "listdir"),
        (os, "scandir"),
        (os, "chmod"),
        (io, "open"),
        (builtins, "open"),
    ):
        wrap(owner, name, f"{owner.__name__}.{name}")
    for name in ("rename", "replace"):
        wrap(os, name, f"os.{name}")
    return s


def _snapshot(*paths: Path) -> dict:
    return {p: p.read_bytes() for p in paths}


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


def _run(handler, scope, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(handler(scope, receive, send))
    return sent


def _status(sent):
    return next(m for m in sent if m["type"] == "http.response.start")["status"]


def _json(sent):
    return json.loads(
        b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )


def _location(sent):
    start = next(m for m in sent if m["type"] == "http.response.start")
    return dict(start["headers"])[b"location"].decode()


def _form(d: dict) -> bytes:
    return urllib.parse.urlencode(d).encode()


def _pkce_pair():
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


# ── The values that do not have a minted shape ───────────────────────────────


def _bad_values(door) -> list[tuple[str, object]]:
    """Every storage folder sits at <door root>/oauth/<kind>, so from any of
    them '../sibling/victim' reaches the sibling plant and four parent segments
    reach the scratch folder that holds the outside plant."""
    return [
        ("separator", "../sibling/victim"),
        ("parent_segment", "../../../../outside/victim"),
        ("absolute", str(door.outside_dir / "victim")),
        ("nul", "victim\x00"),
        ("too_long", "a" * 5000),
        ("empty", ""),
    ]


_NON_STR = [123, None, b"victim", ["victim"], 4.5]


# ── claude.ai door ────────────────────────────────────────────────────────────


@pytest.fixture
def claude_door(tmp_path, monkeypatch, spy):
    root = tmp_path / "root" / "claude_bridge"
    oauth_dir = root / "oauth"
    dirs = {n: oauth_dir / n for n in ("codes", "tokens", "refresh", "approvals")}
    for d in dirs.values():
        d.mkdir(parents=True)
    monkeypatch.setattr(claude_oauth, "_OAUTH_DIR", oauth_dir)
    monkeypatch.setattr(claude_oauth, "_CODES_DIR", dirs["codes"])
    monkeypatch.setattr(claude_oauth, "_TOKENS_DIR", dirs["tokens"])
    monkeypatch.setattr(claude_oauth, "_REFRESH_DIR", dirs["refresh"])
    monkeypatch.setattr(claude_oauth, "_APPROVALS_DIR", dirs["approvals"])
    monkeypatch.setattr(claude_oauth, "_CLIENTS_FILE", root / "oauth_clients.json")

    async def _no_live_bridge(*args, **kwargs):
        raise AssertionError("a test reached for the live bridge")

    monkeypatch.setattr(claude_oauth, "_bridge_call", _no_live_bridge)

    claude_oauth._save_clients(
        {
            CLAUDE_CLIENT: {
                "client_id": CLAUDE_CLIENT,
                "redirect_uris": [CLAUDE_CALLBACK],
                "grant_types": ["authorization_code", "refresh_token"],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )

    # A real family, so a planted record can name it (revoke would sweep it).
    real = claude_oauth._mint_token_pair(
        CLAUDE_CLIENT, "native", claude_oauth.CANONICAL_RESOURCE, secrets.token_hex(16)
    )
    real_family = claude_oauth.load_valid_access(real["access_token"])["family_id"]

    verifier, challenge = _pkce_pair()
    now = datetime.now(timezone.utc)
    # One record that every entry point would accept if it were reached: a
    # fresh code for this client (PKCE included), a live access pass, an
    # active refresh pass, naming the real family.
    planted = {
        "client_id": CLAUDE_CLIENT,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "native",
        "audience": claude_oauth.CANONICAL_RESOURCE,
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "substrate": claude_oauth.SUBSTRATE,
        "token_type": "access",
        "status": "active",
        "family_id": real_family,
    }
    sibling_dir = oauth_dir / "sibling"
    outside_dir = tmp_path / "outside"
    sibling_dir.mkdir()
    outside_dir.mkdir()
    sibling = sibling_dir / "victim.json"
    outside = outside_dir / "victim.json"
    for p in (sibling, outside):
        p.write_text(json.dumps(planted))
    before = _snapshot(sibling, outside)
    listing = {k: sorted(os.listdir(d)) for k, d in dirs.items()}
    spy.armed = True
    return SimpleNamespace(
        before=before,
        listing=listing,
        dirs=dirs,
        sibling=sibling,
        outside=outside,
        outside_dir=outside_dir,
        verifier=verifier,
        real=real,
    )


def _claude_exchange(door, code):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": door.verifier,
        "redirect_uri": CLAUDE_CALLBACK,
        "client_id": CLAUDE_CLIENT,
    }
    return _run(claude_oauth.handle_token, _scope(), _form(form))


def _claude_refresh(door, value):
    form = {"grant_type": "refresh_token", "refresh_token": value, "client_id": CLAUDE_CLIENT}
    return _run(claude_oauth.handle_token, _scope(), _form(form))


def _claude_revoke(door, value):
    return _run(claude_oauth.handle_revoke, _scope(), _form({"token": value}))


def _claude_mcp(door, value):
    headers = [(b"authorization", f"Bearer {value}".encode())]
    return _run(
        mcp_native.handle_claude_mcp, _scope(method="POST", path="/claude/mcp", headers=headers)
    )


def _assert_untouched(door, before, spy):
    assert door.sibling.exists() and door.outside.exists()
    assert _snapshot(door.sibling, door.outside) == before
    assert spy.calls == [], spy.calls


_CLAUDE_ROUTES = {
    # entry point, what a refused value must get back
    "token_exchange": (_claude_exchange, 400, "Authorization code not found"),
    "token_refresh": (_claude_refresh, 400, "Refresh token not found"),
    "revoke": (_claude_revoke, 200, None),
    "mcp_gate": (_claude_mcp, 401, None),
}


@pytest.mark.parametrize("route", sorted(_CLAUDE_ROUTES))
@pytest.mark.parametrize("case", range(6))
def test_claude_route_refuses_unshaped_value(claude_door, spy, route, case):
    name, value = _bad_values(claude_door)[case]
    before = claude_door.before
    call, status, description = _CLAUDE_ROUTES[route]
    sent = call(claude_door, value)
    spy.armed = False
    assert _status(sent) == status, (name, sent)
    if description:
        assert _json(sent)["error_description"] == description
    _assert_untouched(claude_door, before, spy)
    # the real family was not revoked by a planted record naming it
    assert claude_oauth.load_valid_access(claude_door.real["access_token"]) is not None


_CLAUDE_HELPERS = {
    "_load_code": lambda v: claude_oauth._load_code(v),
    "_delete_code": lambda v: claude_oauth._delete_code(v),
    "_load_record_access": lambda v: claude_oauth._load_record("access", v),
    "_load_record_refresh": lambda v: claude_oauth._load_record("refresh", v),
    "load_valid_access": lambda v: claude_oauth.load_valid_access(v),
    "is_valid_oauth_token": lambda v: claude_oauth.is_valid_oauth_token(v),
}


@pytest.mark.parametrize("helper", sorted(_CLAUDE_HELPERS))
@pytest.mark.parametrize("case", range(6 + len(_NON_STR)))
def test_claude_helper_refuses_unshaped_value(claude_door, spy, helper, case):
    values = _bad_values(claude_door) + [("non_str", v) for v in _NON_STR]
    name, value = values[case]
    before = claude_door.before
    result = _CLAUDE_HELPERS[helper](value)
    spy.armed = False
    assert result in (None, False), (name, result)
    _assert_untouched(claude_door, before, spy)


@pytest.mark.parametrize("kind", ["access", "refresh"])
@pytest.mark.parametrize("case", range(6 + len(_NON_STR)))
def test_claude_save_record_refuses_unshaped_value(claude_door, spy, kind, case):
    """The refresh route re-saves the record at the presented value's path, so
    the writer must refuse too, and loudly (a refused write is never silent)."""
    values = _bad_values(claude_door) + [("non_str", v) for v in _NON_STR]
    name, value = values[case]
    before = claude_door.before
    with pytest.raises(ValueError):
        claude_oauth._save_record(kind, value, {"x": 1})
    spy.armed = False
    _assert_untouched(claude_door, before, spy)


@pytest.mark.parametrize(
    "shape_name, attr",
    [("code", "_CODES_DIR"), ("access", "_TOKENS_DIR"), ("refresh", "_REFRESH_DIR")],
)
def test_claude_second_line_holds_when_shape_check_is_bypassed(
    claude_door, spy, monkeypatch, shape_name, attr
):
    """Behind the shape check: a built path whose parent is not the storage
    folder is refused even if a shape somehow let the value through."""
    anything = re.compile(r".*", re.S)
    monkeypatch.setattr(claude_oauth, "_CODE_SHAPE", anything)
    monkeypatch.setattr(claude_oauth, "_ACCESS_SHAPE", anything)
    monkeypatch.setattr(claude_oauth, "_REFRESH_SHAPE", anything)
    before = claude_door.before
    for _, value in _bad_values(claude_door)[:3]:
        if shape_name == "code":
            assert claude_oauth._load_code(value) is None
            claude_oauth._delete_code(value)
        else:
            assert claude_oauth._load_record(shape_name, value) is None
    spy.armed = False
    assert _snapshot(claude_door.sibling, claude_door.outside) == before
    assert not any("victim" in p for _, p in spy.calls), spy.calls


def test_claude_right_shape_never_issued_is_not_found(claude_door, spy):
    listing, before = claude_door.listing, claude_door.before
    code = secrets.token_urlsafe(32)
    access = secrets.token_hex(32)
    refresh = "cbr_" + secrets.token_urlsafe(32)
    assert CODE_SHAPE.fullmatch(code) and ACCESS_SHAPE.fullmatch(access)
    assert REFRESH_SHAPE.fullmatch(refresh)

    sent = _claude_exchange(claude_door, code)
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Authorization code not found"
    sent = _claude_refresh(claude_door, refresh)
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Refresh token not found"
    assert _status(_claude_revoke(claude_door, access)) == 200
    assert _status(_claude_revoke(claude_door, refresh)) == 200
    assert _status(_claude_mcp(claude_door, access)) == 401
    spy.armed = False

    assert _snapshot(claude_door.sibling, claude_door.outside) == before
    assert {k: sorted(os.listdir(d)) for k, d in claude_door.dirs.items()} == listing
    allowed = {claude_door.dirs["codes"], claude_door.dirs["tokens"], claude_door.dirs["refresh"]}
    for _, p in spy.calls:
        assert Path(p).parent in allowed, p


def test_claude_minted_code_and_passes_still_work_end_to_end(claude_door, monkeypatch):
    """A code minted by the module's only mint site (authorize POST, owner's
    tap stubbed as confirmed) exchanges once, its passes work, refresh
    rotates, revoke revokes, and the code cannot be used twice."""

    async def _confirmed(aid):
        return {"approved": True}

    monkeypatch.setattr(claude_oauth, "_bridge_approval_confirm", _confirmed)
    verifier, challenge = _pkce_pair()
    aid = "apr_" + secrets.token_urlsafe(24)
    claude_oauth._save_approval(
        aid,
        {
            "binding": claude_oauth._compute_binding(
                CLAUDE_CLIENT, CLAUDE_CALLBACK, claude_oauth.CANONICAL_RESOURCE, challenge
            )
        },
    )
    form = {
        "action": "approve",
        "client_id": CLAUDE_CLIENT,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "approval_id": aid,
    }
    sent = _run(claude_oauth.handle_authorize, _scope(), _form(form))
    assert _status(sent) == 302
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(_location(sent)).query)["code"][0]
    assert CODE_SHAPE.fullmatch(code)

    claude_door.verifier = verifier
    sent = _claude_exchange(claude_door, code)
    assert _status(sent) == 200, _json(sent)
    pair = _json(sent)
    assert ACCESS_SHAPE.fullmatch(pair["access_token"])
    assert REFRESH_SHAPE.fullmatch(pair["refresh_token"])
    assert claude_oauth.load_valid_access(pair["access_token"]) is not None

    # single use
    sent = _claude_exchange(claude_door, code)
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Authorization code not found"

    sent = _claude_refresh(claude_door, pair["refresh_token"])
    assert _status(sent) == 200, _json(sent)
    rotated = _json(sent)
    assert claude_oauth._load_record("refresh", pair["refresh_token"])["status"] == "rotated"
    assert claude_oauth.load_valid_access(rotated["access_token"]) is not None

    assert _status(_claude_revoke(claude_door, rotated["access_token"])) == 200
    assert claude_oauth.load_valid_access(rotated["access_token"]) is None
    # the other family is untouched
    assert claude_oauth.load_valid_access(claude_door.real["access_token"]) is not None


# ── The two older doors (openai, grok) ───────────────────────────────────────


_OLD = {"openai": openai_oauth, "grok": grok_oauth}


@pytest.fixture(params=sorted(_OLD))
def old_door(request, tmp_path, monkeypatch, spy):
    mod = _OLD[request.param]
    root = tmp_path / "root" / f"{request.param}_bridge"
    oauth_dir = root / "oauth"
    codes, tokens = oauth_dir / "codes", oauth_dir / "tokens"
    codes.mkdir(parents=True)
    tokens.mkdir(parents=True)
    monkeypatch.setattr(mod, "_OAUTH_DIR", oauth_dir)
    monkeypatch.setattr(mod, "_CODES_DIR", codes)
    monkeypatch.setattr(mod, "_TOKENS_DIR", tokens)
    clients_file = root / "oauth_clients.json"
    clients_file.write_text(
        json.dumps(
            {
                OLD_CLIENT: {
                    "client_id": OLD_CLIENT,
                    "redirect_uri_patterns": [OLD_CALLBACK],
                }
            }
        )
    )
    monkeypatch.setattr(mod, "_CLIENTS_FILE", clients_file)

    verifier, challenge = _pkce_pair()
    planted = {
        "client_id": OLD_CLIENT,
        "redirect_uri": OLD_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "ring1",
        "issued_at": datetime.now(timezone.utc).isoformat(),
        "substrate": mod.SUBSTRATE,
    }
    sibling_dir = oauth_dir / "sibling"
    outside_dir = tmp_path / "outside"
    sibling_dir.mkdir()
    outside_dir.mkdir()
    sibling = sibling_dir / "victim.json"
    outside = outside_dir / "victim.json"
    for p in (sibling, outside):
        p.write_text(json.dumps(planted))
    dirs = {"codes": codes, "tokens": tokens}
    before = _snapshot(sibling, outside)
    listing = {k: sorted(os.listdir(d)) for k, d in dirs.items()}
    spy.armed = True
    return SimpleNamespace(
        before=before,
        listing=listing,
        name=request.param,
        mod=mod,
        dirs=dirs,
        sibling=sibling,
        outside=outside,
        outside_dir=outside_dir,
        verifier=verifier,
    )


def _old_exchange(door, code):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": door.verifier,
        "redirect_uri": OLD_CALLBACK,
        "client_id": OLD_CLIENT,
    }
    return _run(door.mod.handle_token, _scope(), _form(form))


@pytest.mark.parametrize("case", range(6))
def test_old_door_token_exchange_refuses_unshaped_code(old_door, spy, case):
    name, value = _bad_values(old_door)[case]
    before = old_door.before
    sent = _old_exchange(old_door, value)
    spy.armed = False
    assert _status(sent) == 400, (name, sent)
    assert _json(sent)["error_description"] == "Authorization code not found"
    _assert_untouched(old_door, before, spy)


_OLD_HELPERS = {
    "_load_code": lambda m, v: m._load_code(v),
    "_delete_code": lambda m, v: m._delete_code(v),
    "_load_token": lambda m, v: m._load_token(v),
    "is_valid_oauth_token": lambda m, v: m.is_valid_oauth_token(v),
}


@pytest.mark.parametrize("helper", sorted(_OLD_HELPERS))
@pytest.mark.parametrize("case", range(6 + len(_NON_STR)))
def test_old_door_helper_refuses_unshaped_value(old_door, spy, helper, case):
    values = _bad_values(old_door) + [("non_str", v) for v in _NON_STR]
    name, value = values[case]
    before = old_door.before
    result = _OLD_HELPERS[helper](old_door.mod, value)
    spy.armed = False
    assert result in (None, False), (name, result)
    _assert_untouched(old_door, before, spy)


def test_old_door_second_line_holds_when_shape_check_is_bypassed(old_door, spy, monkeypatch):
    anything = re.compile(r".*", re.S)
    monkeypatch.setattr(old_door.mod, "_CODE_SHAPE", anything)
    monkeypatch.setattr(old_door.mod, "_ACCESS_SHAPE", anything)
    before = old_door.before
    for _, value in _bad_values(old_door)[:3]:
        assert old_door.mod._load_code(value) is None
        old_door.mod._delete_code(value)
        assert old_door.mod._load_token(value) is None
        assert old_door.mod.is_valid_oauth_token(value) is False
    spy.armed = False
    assert _snapshot(old_door.sibling, old_door.outside) == before
    assert not any("victim" in p for _, p in spy.calls), spy.calls


def test_old_door_right_shape_never_issued_is_not_found(old_door, spy):
    listing, before = old_door.listing, old_door.before
    sent = _old_exchange(old_door, secrets.token_urlsafe(32))
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Authorization code not found"
    assert old_door.mod.is_valid_oauth_token(secrets.token_hex(32)) is False
    spy.armed = False
    assert _snapshot(old_door.sibling, old_door.outside) == before
    assert {k: sorted(os.listdir(d)) for k, d in old_door.dirs.items()} == listing
    for _, p in spy.calls:
        assert Path(p).parent in set(old_door.dirs.values()), p


def test_old_door_minted_code_and_pass_still_work_end_to_end(old_door, monkeypatch):
    # Since the hardening of 2026-12-18 (HQ) sign-in on these doors is closed
    # unless the owner opens the switch, and an approval must carry the
    # one-time value the consent page handed out (tests/test_walls_signin_closed.py).
    monkeypatch.setenv(old_door.mod.SIGNIN_SWITCH_ENV, "true")
    monkeypatch.setattr(old_door.mod, "_PENDING_CONSENTS", {})
    verifier, challenge = _pkce_pair()
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": OLD_CLIENT,
            "redirect_uri": OLD_CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    page = _run(old_door.mod.handle_authorize, _scope("GET", query=query))
    assert _status(page) == 200
    consent_id = (
        re.search(
            rb'name="consent_id" value="([^"]+)"',
            b"".join(m.get("body", b"") for m in page if m["type"] == "http.response.body"),
        )
        .group(1)
        .decode()
    )
    start = next(m for m in page if m["type"] == "http.response.start")
    cookie = dict(start["headers"])[b"set-cookie"].split(b";", 1)[0]
    form = {"action": "approve", "consent_id": consent_id}
    sent = _run(old_door.mod.handle_authorize, _scope(headers=[(b"cookie", cookie)]), _form(form))
    assert _status(sent) == 302
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(_location(sent)).query)["code"][0]
    assert CODE_SHAPE.fullmatch(code)

    old_door.verifier = verifier
    sent = _old_exchange(old_door, code)
    assert _status(sent) == 200, _json(sent)
    access = _json(sent)["access_token"]
    assert ACCESS_SHAPE.fullmatch(access)
    assert old_door.mod.is_valid_oauth_token(access) is True

    sent = _old_exchange(old_door, code)  # single use
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "Authorization code not found"


def test_claude_challengeless_code_of_the_minted_shape_still_fails_pkce(claude_door):
    """The existing test_challengeless_code_fails_closed plants a 'forged-...'
    code, which the shape check now refuses before the PKCE branch it is named
    for. This keeps that branch guarded: a code of the minted shape stored with
    no challenge reaches the exchange and is refused for PKCE."""
    code = secrets.token_urlsafe(32)
    claude_oauth._save_code(
        code,
        {
            "client_id": CLAUDE_CLIENT,
            "redirect_uri": CLAUDE_CALLBACK,
            "code_challenge": "",
            "code_challenge_method": "S256",
            "scope": "native",
            "audience": claude_oauth.CANONICAL_RESOURCE,
            "issued_at": datetime.now(timezone.utc).isoformat(),
            "substrate": claude_oauth.SUBSTRATE,
        },
    )
    sent = _claude_exchange(claude_door, code)
    assert _status(sent) == 400
    assert _json(sent)["error_description"] == "PKCE verification failed (S256 required)"
    assert claude_oauth._load_code(code) is None  # still single use


def test_pure_separator_value_is_refused_everywhere(claude_door, spy):
    """A separator with no parent segment, on every claude.ai helper."""
    for helper in _CLAUDE_HELPERS.values():
        assert helper("sub/victim") in (None, False)
    spy.armed = False
    assert spy.calls == []
