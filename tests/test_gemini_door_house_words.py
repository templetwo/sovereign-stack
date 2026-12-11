"""Words that belonged to one house, in a public repository (the Gemini door tidy-up of 2026-12-07).

Text only, no behaviour: the guard's unreadable-index docstring and the
door's registry-full answer say "the owner"; the guard module's count of the
edits made in its move is true; the docstrings of _prune_expired and
revoke_family say what this door's code does (no periodic revoke-all, no
rotation to replay; the owner's command exists).
"""

from __future__ import annotations

import asyncio
import json
import re

from gemini_bridge import oauth

from sovereign_stack import protected_guard

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def test_t4_the_unreadable_index_docstring_says_the_owner():
    doc = " ".join(protected_guard.ProtectedIndexUnreadable.__doc__.split())
    assert "For material reserved to the owner the second is the only defensible one" in doc, doc


def test_t4_the_move_docstring_counts_the_edits_it_lists():
    doc = protected_guard.__doc__
    stated = re.search(r"(\w+) edits were made in the move, and only these:\n", doc)
    assert stated, "the sentence that counts the edits is gone"
    block = doc[stated.end() :].split("\n\n", 1)[0]
    listed = re.findall(r"^\s+(\d+)\. ", block, re.M)
    assert listed == [str(i) for i in range(1, len(listed) + 1)], listed
    assert _WORDS[stated.group(1).lower()] == len(listed), (stated.group(1), listed)


def test_t4_the_registry_full_answer_says_the_owner(tmp_path, monkeypatch):
    for name in ("codes", "tokens", "refresh", "approvals"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tmp_path / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", tmp_path / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_CODES_DIR", tmp_path / "codes")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")
    monkeypatch.setattr(oauth, "MAX_REGISTERED_CLIENTS", 1)
    callback = "https://antigravity.google/oauth-callback"
    oauth._save_clients(
        {
            "gemini-held": {
                "client_id": "gemini-held",
                "client_name": "held",
                "redirect_uris": [callback],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )
    # The one client holds a pass, so it cannot be evicted: the registry is full.
    oauth._mint_token_pair("gemini-held", "ring1", oauth.CANONICAL_RESOURCE, "fam-held")
    body = json.dumps({"redirect_uris": [callback], "client_name": "another"}).encode()
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "method": "POST", "path": "/gemini/oauth/register", "headers": []}
    asyncio.run(oauth.handle_register(scope, receive, send))
    assert sent[0]["status"] == 429
    answer = json.loads(b"".join(m.get("body", b"") for m in sent[1:]))
    assert answer["error"] == "registration_limit_reached"
    assert answer["error_description"] == (
        "Client registry is full of active clients. The owner can prune "
        "by clearing the gemini_bridge OAuth client registry."
    )


def test_t4_the_prune_and_revoke_docstrings_say_what_this_door_does():
    prune = " ".join(oauth._prune_expired.__doc__.split())
    revoke = " ".join(oauth.revoke_family.__doc__.split())
    assert "periodic revoke-all" not in prune
    assert "replayed rotations" not in revoke
    assert "gemini_bridge.cli" in prune and "gemini_bridge.cli" in revoke
    assert "do not rotate" in revoke
    assert "_prune_stale_approvals" in prune
