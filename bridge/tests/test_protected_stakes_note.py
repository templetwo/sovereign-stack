"""The note kept beside a protected record is held back too, on both non-owner paths.

THE GAP (a follow-up of 2026-12-19). On the bridge's two non-owner paths
(a seat on the socket, and a scoped pass) a text-producing read had the
designated record's OWN text removed from its prose, but not the stakes note
the Stack keeps beside that record in its archive layer. The Gemini, ChatGPT
and Grok doors already searched for both. These tests hold that the bridge's
two paths now search for both, fail closed the same way when the notes cannot
be loaded, and leave the owner's own credential path as it was.

EVERY RECORD AND EVERY NOTE HERE IS MADE UP, AND EVERY ROOT (HOME,
SOVEREIGN_ROOT, the chronicle, the archive layer) IS A tmp_path. Nothing in
this file reads, names or derives from a real designated record or note.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import seat_identity as si  # noqa: E402
import seat_socket as ss  # noqa: E402
import session_tokens as st  # noqa: E402

import bridge  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SEAT = "grok-build-studio"

SECRET = {
    "timestamp": "2026-01-01T00:00:00Z",
    "domain": "synthetic,protected,fixture",
    "content": (
        "SYNTHETIC RECORD BODY, invented for this test and designated in this "
        "test, long enough for the forty-character search window."
    ),
}
ORDINARY = {
    "timestamp": "2026-01-02T00:00:00Z",
    "domain": "synthetic,ordinary,fixture",
    "content": "an ordinary synthetic entry that must survive the filter",
}
# The made-up note kept beside SECRET. It shares no forty-character run with
# SECRET's body, so a search for the body alone cannot find it.
NOTE = (
    "MADE-UP STAKES NOTE: a felt account invented here, kept in the archive "
    "layer beside the designated record and never inside the record itself."
)
ARCHIVE_ID = "7" * 64
ORDINARY_PROSE = "the read found one ordinary synthetic entry and nothing else of note"


def claim_id(entry):
    preimage = "\x1f".join(entry.get(f, "") for f in ("timestamp", "domain", "content"))
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


SECRET_ID = claim_id(SECRET)


class StampPeer:
    def __init__(self, app, verified):
        self.app, self.verified = app, verified

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and self.verified is not None:
            ext = dict(scope.get("extensions") or {})
            ext[ss.SEAT_PEER_EXT] = self.verified
            scope = {**scope, "extensions": ext}
        await self.app(scope, receive, send)


@pytest.fixture
def house(monkeypatch, tmp_path):
    """A tmp home and Stack root: one designated record, its note, one seat."""
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "sovereign"
    chronicle = root / "chronicle"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.setenv("SOVEREIGN_CHRONICLE", str(chronicle))
    monkeypatch.setattr(st, "DB_PATH", root / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)

    reg = root / "hq" / "seats" / "registry.json"
    reg.parent.mkdir(parents=True)
    reg.write_text(json.dumps({"seats": {SEAT: {"kind": "seated", "enabled": True}}}))

    shard = chronicle / "insights" / "synthetic-fixture"
    shard.mkdir(parents=True)
    (shard / "entries.jsonl").write_text(json.dumps(SECRET) + "\n" + json.dumps(ORDINARY) + "\n")

    blob = chronicle / "archives" / "blobs" / f"{ARCHIVE_ID}.txt"
    blob.parent.mkdir(parents=True)
    blob.write_text(NOTE, encoding="utf-8")
    (chronicle / "archives" / "index.jsonl").write_text(
        json.dumps(
            {
                "archive_id": ARCHIVE_ID,
                "sha256": hashlib.sha256(NOTE.encode("utf-8")).hexdigest(),
                "path": str(blob),
                "descriptor": "made-up stakes note",
            }
        )
        + "\n"
    )
    (chronicle / "protected.jsonl").write_text(
        json.dumps(
            {
                "action": "protect",
                "timestamp": "2026-01-01T00:00:01Z",
                "claim_id": SECRET_ID,
                "stakes_archive_id": ARCHIVE_ID,
                "subject": "synthetic",
                "emotion": "invented",
                "designated_by": "test-fixture",
            }
        )
        + "\n"
    )
    return {"chronicle": chronicle, "blob": blob}


@pytest.fixture
def upstream(monkeypatch):
    """The Stack, faked. `result` is what the next call returns."""
    box = {"result": {"ok": True, "result": None}}
    seen = []

    async def fake(tool, args, seat=None):
        seen.append((tool, args))
        return json.loads(json.dumps(box["result"]))

    monkeypatch.setattr(bridge, "call_mcp_tool", fake)
    box["seen"] = seen
    return box


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def pass_token(upstream):
    r = TestClient(bridge.app).post(
        "/api/admin/tokens/mint",
        json={"scope": ["read"], "ttl_hours": 1, "source_instance": "made-up-arriving-seat"},
        headers=_auth(MASTER),
    )
    assert r.status_code == 200, r.text
    upstream["seen"].clear()
    return r.json()["session_token"]


def _pass(token, tool, **args):
    return TestClient(bridge.app).post(
        "/api/call", json={"tool": tool, "arguments": args}, headers=_auth(token)
    )


def _seat(tool, **args):
    peer = {"ok": True, "pid": os.getpid(), "uid": os.getuid(), "seat": SEAT}
    client = TestClient(StampPeer(bridge.app, peer), client=("127.0.0.1", 51234))
    return client.post(
        "/api/call",
        json={"tool": tool, "arguments": args},
        headers={"X-Sovereign-Seat": SEAT},
    )


def _owner(tool, **args):
    return TestClient(bridge.app).post(
        "/api/call", json={"tool": tool, "arguments": args}, headers=_auth(MASTER)
    )


@pytest.fixture(params=["pass", "seat"])
def caller(request, pass_token):
    """Each non-owner path, as one callable: caller(tool, **args) -> response."""
    if request.param == "pass":
        return lambda tool, **args: _pass(pass_token, tool, **args)
    return _seat


TEXT_READS = [
    ("recall_insights", {"query": "x"}),
    ("check_mistakes", {"context": "x"}),
    ("inspect_claim", {"claim_id": claim_id(ORDINARY)}),
]


# ── (a) and (b): a note in rendered prose is held back on both paths ───────


@pytest.mark.parametrize("tool,args", TEXT_READS)
def test_a_note_in_rendered_prose_is_held_back(house, upstream, caller, tool, args):
    upstream["result"] = {"ok": True, "result": f"the entry carried this beside it: {NOTE} end."}
    r = caller(tool, **args)
    assert r.status_code == 200, r.text
    body = r.json()
    assert NOTE not in r.text, f"{tool} returned the note kept beside a protected record"
    assert si.WITHHELD_MARK in body["result"]
    assert body["withheld_protected"] >= 1
    assert [t for t, _ in upstream["seen"]] == [tool]


def test_a_note_nested_in_a_result_object_is_held_back(house, upstream, caller):
    """Prose inside a structure that carries no claim id, so the entry filter
    has nothing to recognise; only the text search can find the note."""
    upstream["result"] = {
        "ok": True,
        "result": {"rendered": [f"line one; {NOTE}", "line two"], "returned": 2},
    }
    r = caller("recall_insights", query="x")
    assert r.status_code == 200, r.text
    assert NOTE not in r.text
    assert r.json()["withheld_protected"] >= 1


def test_a_note_in_the_error_string_is_held_back(house, upstream, caller):
    upstream["result"] = {"ok": False, "error": f"could not finish: {NOTE}"}
    r = caller("recall_insights", query="x")
    assert NOTE not in r.text
    assert r.json()["withheld_protected"] >= 1


def test_a_note_in_an_idempotency_replay_is_held_back(house, upstream, pass_token):
    """The replay leg is re-certified with the same tuple, so it also searches
    for the note. A replay is served from the cache, not from the Stack."""
    upstream["result"] = {"ok": True, "result": f"prose with {NOTE}"}
    body = {"tool": "recall_insights", "arguments": {"query": "x"}, "idempotency_key": "k-note"}
    c = TestClient(bridge.app)
    first = c.post("/api/call", json=body, headers=_auth(pass_token))
    assert first.status_code == 200, first.text
    replay = c.post("/api/call", json=body, headers=_auth(pass_token))
    assert replay.json().get("idempotent_replay") is True
    assert NOTE not in replay.text
    assert len(upstream["seen"]) == 1


# ── (c) the owner's own credential gets the result whole ───────────────────


def test_the_owner_credential_still_gets_the_note_whole(house, upstream):
    prose = f"the entry carried this beside it: {NOTE} end."
    upstream["result"] = {"ok": True, "result": prose}
    r = _owner("recall_insights", query="x")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"] == prose
    assert "withheld_protected" not in body


# ── (d) when the notes cannot be loaded, the non-owner read is held back ───


def _break_by_deleting_the_note(house):
    house["blob"].unlink()


def _break_by_changing_the_note(house):
    house["blob"].write_text(NOTE + " changed after it was archived", encoding="utf-8")


def _break_by_removing_the_archive_index(house):
    (house["chronicle"] / "archives" / "index.jsonl").unlink()


@pytest.mark.parametrize(
    "breaker",
    [
        _break_by_deleting_the_note,
        _break_by_changing_the_note,
        _break_by_removing_the_archive_index,
    ],
)
def test_when_the_notes_cannot_be_loaded_a_text_read_is_held_back(house, upstream, caller, breaker):
    breaker(house)
    upstream["result"] = {"ok": True, "result": ORDINARY_PROSE}
    r = caller("recall_insights", query="x")
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert "Refused rather than served" in detail
    assert "stakes archive" in detail
    assert ORDINARY_PROSE not in r.text
    assert upstream["seen"] == [], "the call reached the Stack before being held back"


def test_when_the_notes_cannot_be_loaded_the_owner_still_reads(house, upstream):
    _break_by_deleting_the_note(house)
    upstream["result"] = {"ok": True, "result": ORDINARY_PROSE}
    r = _owner("recall_insights", query="x")
    assert r.status_code == 200, r.text
    assert r.json()["result"] == ORDINARY_PROSE


def test_when_the_stakes_loader_raises_a_text_read_is_held_back(
    house, upstream, caller, monkeypatch
):
    """The loader's own refusal, whatever its cause, holds the read back."""

    def refuse(index):
        raise si.ProtectedBodiesUnavailable("made-up loader failure")

    monkeypatch.setattr(si, "load_protected_stakes", refuse, raising=False)
    upstream["result"] = {"ok": True, "result": ORDINARY_PROSE}
    r = caller("recall_insights", query="x")
    assert r.status_code == 403, r.text
    assert "made-up loader failure" in r.json()["detail"]
    assert upstream["seen"] == []


# ── (e) results with neither the record nor the note pass exactly as before ─


@pytest.mark.parametrize("tool,args", TEXT_READS)
def test_ordinary_prose_passes_unchanged(house, upstream, caller, tool, args):
    upstream["result"] = {"ok": True, "result": ORDINARY_PROSE}
    r = caller(tool, **args)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"] == ORDINARY_PROSE
    assert body["withheld_protected"] == 0


def test_the_record_body_alone_is_still_counted_once(house, upstream, caller):
    """Adding the note to the search does not change the count for a result
    that carries only the record's own text."""
    upstream["result"] = {"ok": True, "result": f"it said: {SECRET['content']}"}
    r = caller("recall_insights", query="x")
    assert r.status_code == 200, r.text
    body = r.json()
    assert SECRET["content"] not in r.text
    assert body["withheld_protected"] == 1


def test_a_structured_read_does_not_load_the_notes(house, upstream, caller, monkeypatch):
    """The notes are loaded for text-producing reads only, as the record
    bodies are: a structured read neither reads the archive layer nor is
    refused when it cannot be read."""
    _break_by_deleting_the_note(house)
    calls = []
    real = getattr(si, "load_protected_stakes", lambda index: ())

    def counting(index):
        calls.append(index)
        return real(index)

    monkeypatch.setattr(si, "load_protected_stakes", counting, raising=False)
    upstream["result"] = {"ok": True, "result": {"phase": "made-up"}}
    r = caller("spiral_status")
    assert r.status_code == 200, r.text
    assert r.json()["withheld_protected"] == 0
    assert calls == []
