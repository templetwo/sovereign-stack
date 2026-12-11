"""A limit that is reached says so in the log (round 1, F7 b; reader B item 28).

Each limit the review found reached in silence now writes one log line when it
is reached, with the size or age that reached it and the bound, and no text
the caller supplied. Raw ASGI scopes, module storage in tmp_path, no network.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest
from gemini_bridge import oauth

G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"
MARK = "CALLERTEXT-zq7"  # caller-supplied text that must never reach a log line


def _scope(method="POST", path="/gemini/oauth/token"):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 5000),
    }


def _run(handler, scope, chunks):
    sent = []
    queue = list(chunks)

    async def receive():
        body = queue.pop(0) if queue else b""
        return {"type": "http.request", "body": body, "more_body": bool(queue)}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent


def _status(sent):
    return sent[0]["status"]


def _lines(caplog):
    return [r.getMessage() for r in caplog.records]


@pytest.fixture
def gemini(tmp_path, monkeypatch):
    base = tmp_path / "gemini"
    for name in ("codes", "tokens", "refresh", "approvals"):
        (base / name).mkdir(parents=True)
    monkeypatch.setattr(oauth, "_CODES_DIR", base / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", base / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", base / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", base / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", base / "oauth_clients.json")
    return base


def test_the_oauth_body_cap_logs_the_size_that_reached_it(gemini, monkeypatch, caplog):
    monkeypatch.setattr(oauth, "MAX_OAUTH_BODY_BYTES", 1000)
    chunks = [(MARK * 50).encode()[:700], (MARK * 50).encode()[:700]]
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.oauth"):
        sent = _run(oauth.handle_token, _scope(), chunks)
    assert _status(sent) == 413
    lines = _lines(caplog)
    assert any("1400" in m and "1000" in m for m in lines), lines
    assert not any(MARK in m for m in lines)


def test_the_redirect_length_bound_logs_the_length(gemini, caplog):
    long_uri = G_CALLBACK + "/" + MARK + "a" * 600
    body = json.dumps({"redirect_uris": [long_uri], "client_name": MARK}).encode()
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.oauth"):
        sent = _run(oauth.handle_register, _scope(path="/gemini/oauth/register"), [body])
    assert _status(sent) == 400
    lines = _lines(caplog)
    assert any(str(len(long_uri)) in m and str(oauth.MAX_REDIRECT_URI_CHARS) in m for m in lines)
    assert not any(MARK in m for m in lines)


def test_the_client_registry_cap_logs_the_count(gemini, monkeypatch, caplog):
    monkeypatch.setattr(oauth, "MAX_REGISTERED_CLIENTS", 2)
    monkeypatch.setattr(oauth, "_evict_one_stale_client", lambda clients: False)
    oauth._save_clients(
        {
            f"gemini-c{i}": {
                "client_id": f"gemini-c{i}",
                "redirect_uris": [G_CALLBACK + str(i)],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
            for i in range(2)
        }
    )
    body = json.dumps({"redirect_uris": [G_CALLBACK], "client_name": MARK}).encode()
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.oauth"):
        sent = _run(oauth.handle_register, _scope(path="/gemini/oauth/register"), [body])
    assert _status(sent) == 429
    lines = _lines(caplog)
    assert any("2" in m and "registration" in m.lower() for m in lines), lines
    assert not any(MARK in m for m in lines)


def test_an_expired_code_logs_its_age_and_the_lifetime(gemini, caplog):
    code = "a" * 43
    issued = datetime.now(timezone.utc) - timedelta(seconds=oauth.CODE_TTL_SECONDS + 120)
    oauth._save_code(
        code,
        {
            "client_id": "gemini-x",
            "issued_at": issued.isoformat(),
            "redirect_uri": G_CALLBACK,
            "code_challenge": "c",
            "code_challenge_method": "S256",
        },
    )
    assert oauth._load_code(code) is not None
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": MARK,
            "redirect_uri": G_CALLBACK,
            "client_id": "gemini-x",
        }
    ).encode()
    with caplog.at_level(logging.INFO, logger="gemini_bridge.oauth"):
        sent = _run(oauth.handle_token, _scope(), [body])
    assert _status(sent) == 400
    lines = [m for m in _lines(caplog) if "code" in m.lower() and "expired" in m.lower()]
    assert lines, _lines(caplog)
    assert any(str(oauth.CODE_TTL_SECONDS) in m for m in lines)
    assert not any(MARK in m for m in _lines(caplog))


def test_an_expired_refresh_pass_logs_its_lifetime(gemini, caplog):
    rt = "gbr_" + "b" * 43
    path = oauth._store_path("refresh", rt)
    assert path is not None
    path.write_text(
        json.dumps(
            {
                "substrate": oauth.SUBSTRATE,
                "status": "active",
                "client_id": "gemini-x",
                "family_id": "fam",
                "audience": oauth.CANONICAL_RESOURCE,
                "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(),
            }
        )
    )
    body = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": rt, "client_id": "gemini-x"}
    ).encode()
    with caplog.at_level(logging.INFO, logger="gemini_bridge.oauth"):
        sent = _run(oauth.handle_token, _scope(), [body])
    assert _status(sent) == 400
    lines = [m for m in _lines(caplog) if "refresh" in m.lower() and "expired" in m.lower()]
    assert lines and any(str(oauth.REFRESH_TOKEN_TTL_SECONDS) in m for m in lines), _lines(caplog)


def test_the_stakes_size_bound_logs_the_size(tmp_path, monkeypatch, caplog):
    from sovereign_stack import protected
    from sovereign_stack import protected_guard as guard
    from sovereign_stack.memory import ExperientialMemory

    root = tmp_path / "root"
    chron = root / "chronicle"
    chron.mkdir(parents=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    mem = ExperientialMemory(root=str(chron))
    stakes = "Gmtest stakes zq, made up for the bound test. " * 4
    arch = mem.archive_exchange(content=stakes, source="gm-limit", descriptor="dummy")
    mem.record_insight(domain="gmtest,limit", layer="hypothesis", content="Gmtest body for limit.")
    from sovereign_stack import provenance

    cid = next(
        provenance.derive_claim_id(e) for e, _f, _l in provenance.iter_chronicle_entries(chron)
    )
    protected.designate_protected(
        claim_ref=cid,
        stakes_archive_id=arch["archive_id"],
        designated_by="gm-limit",
        chronicle_root=chron,
        subject="gmsubject",
        emotion="gmemotion",
        reason="dummy",
        by="tests",
    )
    monkeypatch.setattr(guard, "PROTECTED_BODIES_MAX_BYTES", 20)
    index = guard.load_protected_index()
    with (
        caplog.at_level(logging.WARNING, logger="sovereign_stack.protected_guard"),
        pytest.raises(guard.ProtectedBodiesUnavailable),
    ):
        guard.load_protected_stakes(index)
    lines = _lines(caplog)
    assert any(str(len(stakes)) in m and "20" in m for m in lines), lines
    assert not any("Gmtest stakes" in m for m in lines)
