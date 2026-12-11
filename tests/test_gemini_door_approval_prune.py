"""Old approval files are removed (the Gemini door tidy-up of 2026-12-07).

The authorize GET writes one file under oauth/approvals/ for every sign-in it
starts; only the approved POST removed it. A sign-in that was denied, expired
or abandoned left its file for ever. The door's pruning now removes files
there that are older than APPROVAL_FILE_MAX_AGE_SECONDS, and never a younger
one. The bound is derived from the two clocks a sign-in runs under (the
bridge's pending window and the waiting page's own stop) and the test below
holds that derivation to both sources.

Age is the file's modification time (an approval file is written once), so a
file that cannot be parsed is aged like any other and is not removed young.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import secrets
import time
import urllib.parse
from pathlib import Path

import pytest
from gemini_bridge import oauth

REPO = Path(__file__).resolve().parent.parent
G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"
CLIENT = "gemini-test-client"


@pytest.fixture
def root(tmp_path, monkeypatch):
    o = tmp_path / "gemini_bridge" / "oauth"
    for name in ("codes", "tokens", "refresh", "approvals"):
        (o / name).mkdir(parents=True)
    monkeypatch.setattr(oauth, "_CODES_DIR", o / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", o / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", o / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", o / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "gemini_bridge" / "oauth_clients.json")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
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

    async def request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        return {"approval_id": "apr_" + secrets.token_urlsafe(24), "code": code}

    async def confirm(aid):
        return {"approved": True}

    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    monkeypatch.setattr(oauth, "_bridge_approval_confirm", confirm)
    return tmp_path


BOUND = oauth.APPROVAL_FILE_MAX_AGE_SECONDS


def _age(path: Path, seconds: float) -> None:
    t = time.time() - seconds
    os.utime(path, (t, t))


def _approval(aid: str | None = None) -> Path:
    aid = aid or "apr_" + secrets.token_urlsafe(24)
    oauth._save_approval(aid, {"aid": aid, "created_at": "x"})
    path = oauth._approval_path(aid)
    assert path.exists()
    return path


def _run(handler, scope, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent


def _scope(method, path, query=""):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 5000),
    }


def _get(challenge: str):
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": CLIENT,
            "redirect_uri": G_CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    sent = _run(oauth.handle_authorize, _scope("GET", "/gemini/oauth/authorize", q))
    assert sent[0]["status"] == 200
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return re.search(rb'name="approval_id" value="([^"]*)"', body).group(1).decode()


def _post(aid: str, challenge: str) -> int:
    form = urllib.parse.urlencode(
        {
            "action": "approve",
            "approval_id": aid,
            "client_id": CLIENT,
            "redirect_uri": G_CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    ).encode()
    return _run(oauth.handle_authorize, _scope("POST", "/gemini/oauth/authorize"), form)[0][
        "status"
    ]


def _challenge() -> str:
    v = secrets.token_urlsafe(48)
    return base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")


# ── the bound, and where it comes from ──────────────────────────────────────


def test_t5_the_bound_is_four_times_the_longer_of_the_two_clocks():
    bridge_src = (REPO / "bridge" / "approval_gate.py").read_text()
    pending = int(re.search(r"^PENDING_WINDOW_SECONDS\s*=\s*(\d+)", bridge_src, re.M).group(1))
    page = oauth._render_waiting_page(
        aid="apr_" + "A" * 32,
        code="a-b",
        client_id=CLIENT,
        redirect_uri=G_CALLBACK,
        bound_audience=oauth.CANONICAL_RESOURCE,
        code_challenge="c",
        scope_str="",
        state="",
        resource="",
        notification_sent=True,
    )
    page_ms = int(re.search(r"var maxMs = (\d+);", page).group(1))
    assert page_ms == oauth.APPROVAL_PAGE_STOP_SECONDS * 1000 == 900_000
    assert pending == 900
    assert oauth.APPROVAL_FILE_MAX_AGE_SECONDS == 4 * max(pending, page_ms // 1000) == 3600


# ── what is removed and what is kept ────────────────────────────────────────


def test_t5_an_old_file_is_removed_and_a_young_one_is_kept(root):
    old, young, edge = _approval(), _approval(), _approval()
    _age(old, BOUND + 60)
    _age(young, BOUND - 60)
    _age(edge, BOUND - 1)
    oauth._prune_expired()
    assert not old.exists()
    assert young.exists() and edge.exists()


def test_t5_an_unreadable_young_file_is_kept_and_an_unreadable_old_one_removed(root):
    young = oauth._APPROVALS_DIR / ("a" * 64 + ".json")
    old = oauth._APPROVALS_DIR / ("b" * 64 + ".json")
    young.write_text("{not json")
    old.write_text("{not json")
    _age(old, BOUND + 60)
    oauth._prune_expired()
    assert young.exists() and not old.exists()


def test_t5_a_file_dated_in_the_future_is_kept(root):
    future = _approval()
    _age(future, -3600)
    oauth._prune_expired()
    assert future.exists()


def test_t5_the_authorize_get_prunes_too(root):
    # A run of sign-ins that never succeed never mints, so pruning only at a
    # mint would never run for them.
    old = _approval()
    _age(old, BOUND + 60)
    _get(_challenge())
    assert not old.exists()
    assert len(list(oauth._APPROVALS_DIR.glob("*.json"))) == 1


def test_t5_a_sign_in_in_flight_still_completes(root):
    challenge = _challenge()
    aid = _get(challenge)
    path = oauth._approval_path(aid)
    # As old as a sign-in can be when its page still submits (the page stops at
    # 900 s), and then some; prune by both paths before the POST.
    _age(path, oauth.APPROVAL_PAGE_STOP_SECONDS + 60)
    oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, "fam-x")
    _get(_challenge())
    assert path.exists()
    assert _post(aid, challenge) == 200
    assert not path.exists()


def test_t5_a_post_after_its_file_was_pruned_is_refused_as_unknown(root):
    challenge = _challenge()
    aid = _get(challenge)
    _age(oauth._approval_path(aid), BOUND + 60)
    oauth._prune_expired()
    assert _post(aid, challenge) == 403
    assert not list(oauth._CODES_DIR.iterdir())


def test_t5_nothing_outside_approvals_is_touched(root, tmp_path):
    o = tmp_path / "gemini_bridge" / "oauth"
    keep = []
    # Old files elsewhere in the door's folders that the approvals prune must
    # not touch (the token prune has its own rules; it is not called here).
    for rel in ("codes/x.json", "tokens/notjson.json", "refresh/y.json", "approvals/readme.txt"):
        p = o / rel
        p.write_text("{not json")
        _age(p, BOUND + 600)
        keep.append(p)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    _age(outside, BOUND + 600)
    link = o / "approvals" / ("c" * 64 + ".json")
    link.symlink_to(outside)
    folder = o / "approvals" / ("d" * 64 + ".json")
    folder.mkdir()
    _age(folder, BOUND + 600)
    clients = (tmp_path / "gemini_bridge" / "oauth_clients.json").read_bytes()
    old = _approval()
    _age(old, BOUND + 60)
    assert oauth._prune_stale_approvals() == 1
    assert not old.exists()
    assert all(p.exists() for p in keep)
    assert outside.exists() and link.is_symlink() and folder.is_dir()
    assert (tmp_path / "gemini_bridge" / "oauth_clients.json").read_bytes() == clients


def test_t5_a_removal_is_logged_with_the_count_and_the_bound_only(root, caplog):
    old = _approval()
    _age(old, BOUND + 60)
    with caplog.at_level(logging.INFO, logger="gemini_bridge.oauth"):
        oauth._prune_expired()
    lines = [r.getMessage() for r in caplog.records if "approval file" in r.getMessage()]
    assert len(lines) == 1
    assert "1 " in lines[0] and str(BOUND) in lines[0]
    assert old.stem not in lines[0]
