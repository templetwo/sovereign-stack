"""Protected records are withheld on a scoped pass, the same as on a seat.

THE FINDING (two independent reads of the bridge, 2026-12-18): the
three protected steps of `/api/call` (refuse a call that addresses a
designated record, drop designated records from the response, remove their
text from rendered prose) ran only for a local seat on the socket. A scoped
pass (`svs_...`, what an approved arrival holds) was checked for its tool name
and nothing else, and `recall_insights` and `inspect_claim` are both in the
`read` scope. The promise in SECURITY.md is that no scope reaches the
protected drawer; the drawer is a designation, not a door, so every read that
can return an entry is another way in.

WHAT THESE TESTS HOLD: on every credential that is not the owner's own, the
same three steps run, and they fail closed when the list or the bodies cannot
be read. The owner's own credential path is unchanged (pinned below).

EVERY RECORD HERE IS MADE UP AND EVERY ROOT IS A tmp_path. Nothing in this
file reads, names or derives from a real designated record.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
import seat_identity as si  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"

SECRET = {
    "timestamp": "2026-01-01T00:00:00Z",
    "domain": "synthetic,protected,fixture",
    "content": (
        "SYNTHETIC FIXTURE CONTENT, invented for this test and designated in "
        "this test, written long enough that the forty-character window the "
        "redactor searches for is well inside it."
    ),
}
ORDINARY = {
    "timestamp": "2026-01-02T00:00:00Z",
    "domain": "synthetic,ordinary,fixture",
    "content": "an ordinary synthetic entry that must survive the filter",
}


def claim_id(entry):
    preimage = "\x1f".join(entry.get(f, "") for f in ("timestamp", "domain", "content"))
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


SECRET_ID = claim_id(SECRET)
STAKES_ARCHIVE_ID = "a" * 64


# A made-up stakes note for the fixture's designation, kept in a made-up
# archive layer under the tmp root. Since 2026-12-19 the bridge searches for
# the stakes note beside each designated record on every text read, and a
# designation whose note cannot be resolved and verified refuses those reads,
# so the fixture's archive id must resolve to a real (made-up) note.
STAKES_NOTE = (
    "SYNTHETIC STAKES NOTE, invented for this test and kept beside the made-up "
    "designated record, long enough for the forty-character search window."
)


def _write_stakes_archive(chronicle, archive_id, note=STAKES_NOTE):
    """Write one made-up archive record and its blob under `chronicle`."""
    archives = chronicle / "archives"
    blobs = archives / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    blob = blobs / f"{archive_id}.txt"
    blob.write_text(note, encoding="utf-8")
    record = {
        "archive_id": archive_id,
        "sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        "path": str(blob),
        "descriptor": "made-up stakes note",
    }
    with (archives / "index.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    return blob


def _designation(cid=SECRET_ID, archive=STAKES_ARCHIVE_ID):
    return json.dumps(
        {
            "action": "protect",
            "timestamp": "2026-01-01T00:00:01Z",
            "claim_id": cid,
            "stakes_archive_id": archive,
            "subject": "synthetic",
            "emotion": "invented",
            "designated_by": "test-fixture",
        }
    )


@pytest.fixture
def house(monkeypatch, tmp_path):
    """A tmp Stack root with one designated record and one ordinary one.

    Returns a writer for the protected list, so a test can empty or damage it.
    """
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    monkeypatch.setenv("SOVEREIGN_CHRONICLE", str(tmp_path / "chronicle"))
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    index = tmp_path / "chronicle" / "protected.jsonl"
    index.parent.mkdir(parents=True)
    # The designated record exists on disk: a designation that cannot be
    # resolved to a body refuses every text-producing read (tested below).
    shard = tmp_path / "chronicle" / "insights" / "synthetic-fixture"
    shard.mkdir(parents=True)
    (shard / "entries.jsonl").write_text(json.dumps(SECRET) + "\n" + json.dumps(ORDINARY) + "\n")
    _write_stakes_archive(tmp_path / "chronicle", STAKES_ARCHIVE_ID)

    def write(text):
        index.write_text(text)

    write(_designation() + "\n")
    write.path = index
    write.shard = shard / "entries.jsonl"
    return write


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
def mint(upstream):
    """Mint a scoped pass with the owner's own credential.

    Minting writes its own grant receipt through the Stack. That write is the
    owner's, not a call made on the pass, so the record of what the Stack saw
    is cleared after it: every count in these tests is of calls ON the pass.
    """

    def _mint(scope):
        r = TestClient(bridge.app).post(
            "/api/admin/tokens/mint",
            json={"scope": scope, "ttl_hours": 1, "source_instance": "made-up-arriving-seat"},
            headers=_auth(MASTER),
        )
        assert r.status_code == 200, r.text
        upstream["seen"].clear()
        return r.json()["session_token"]

    return _mint


def pass_call(token, tool, _extra=None, **args):
    body = {"tool": tool, "arguments": args}
    body.update(_extra or {})
    return TestClient(bridge.app).post("/api/call", json=body, headers=_auth(token))


# ── (i) Addressed by id: the CALL is refused before it reaches the Stack ────


def test_a_pass_asking_inspect_claim_for_a_designated_record_is_refused(house, upstream, mint):
    r = pass_call(mint(["read"]), "inspect_claim", claim_id=SECRET_ID)
    assert r.status_code == 403, r.text
    assert "designated protected" in r.json()["detail"]
    assert upstream["seen"] == [], "the call reached the Stack before being refused"


def test_a_pass_cannot_use_a_prefix_or_a_longer_form_of_the_id(house, upstream, mint):
    token = mint(["read"])
    for candidate in (SECRET_ID[:12], SECRET_ID[:8].upper(), SECRET_ID + "extra"):
        r = pass_call(token, "inspect_claim", claim_id=candidate)
        assert r.status_code == 403, f"{candidate!r} was accepted"
    assert upstream["seen"] == []


def test_a_pass_cannot_fetch_the_archived_stakes_by_their_id(house, upstream, mint):
    token = mint(["read", "write"])  # archive_exchange is in the write scope
    for candidate in (STAKES_ARCHIVE_ID, STAKES_ARCHIVE_ID[:10]):
        r = pass_call(token, "archive_exchange", mode="get", archive_id=candidate)
        assert r.status_code == 403, r.text
    assert upstream["seen"] == []


def test_a_pass_still_reads_an_ordinary_record_by_id(house, upstream, mint):
    """Withholding the designated records must not take the tool away."""
    upstream["result"] = {"ok": True, "result": {"claim_id": claim_id(ORDINARY), "found": True}}
    r = pass_call(mint(["read"]), "inspect_claim", claim_id=claim_id(ORDINARY))
    assert r.status_code == 200, r.text
    assert [t for t, _ in upstream["seen"]] == ["inspect_claim"]


# ── (ii) Returned by a read: the RESPONSE is filtered, and says so ──────────


@pytest.mark.parametrize("tool", ["recall_insights", "season_review", "check_mistakes", "descend"])
def test_a_designated_record_is_dropped_from_a_pass_read(house, upstream, tool, mint):
    upstream["result"] = {
        "ok": True,
        "result": {"items": [dict(ORDINARY), dict(SECRET, claim_id=SECRET_ID)], "returned": 2},
    }
    r = pass_call(mint(["read"]), tool, query="x")
    assert r.status_code == 200, r.text
    body = r.json()
    assert SECRET["content"] not in r.text, f"{tool} returned a designated record to a pass"
    assert [i["content"] for i in body["result"]["items"]] == [ORDINARY["content"]]
    assert body["withheld_protected"] == 1


def test_the_record_as_the_stack_returns_it_coupled_with_stakes_is_dropped(house, upstream, mint):
    """The Stack's own read returns a designated record with its stakes
    attached and its marker set. That is the shape a pass received."""
    coupled = dict(SECRET, _protected=True, _stakes="made-up stakes prose, coupled by the Stack")
    upstream["result"] = {"ok": True, "result": {"items": [coupled, dict(ORDINARY)]}}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.status_code == 200, r.text
    assert SECRET["content"] not in r.text
    assert "made-up stakes prose" not in r.text
    assert r.json()["withheld_protected"] == 1


def test_a_record_with_no_id_on_it_is_still_recognised(house, upstream, mint):
    upstream["result"] = {"ok": True, "result": {"items": [dict(SECRET)]}}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.json()["result"]["items"] == []
    assert r.json()["withheld_protected"] == 1


def test_a_record_held_under_a_key_is_replaced_by_the_stub(house, upstream, mint):
    """inspect_claim answers under `entry`; asking for an ordinary id must not
    return a designated record through a field of the answer."""
    upstream["result"] = {
        "ok": True,
        "result": {"claim_id": claim_id(ORDINARY), "entry": dict(SECRET), "found": True},
    }
    r = pass_call(mint(["read"]), "inspect_claim", claim_id=claim_id(ORDINARY))
    assert r.status_code == 200, r.text
    assert SECRET["content"] not in r.text
    assert r.json()["result"]["entry"] == {
        "withheld": "protected",
        "note": "This record is designated protected and is not returned to seat identity.",
    }
    assert r.json()["withheld_protected"] == 1


def test_the_count_is_stated_for_a_pass_even_when_zero(house, upstream, mint):
    """ "The filter ran and removed nothing" and "the filter did not run" are
    different facts; an absent field would make them look the same."""
    upstream["result"] = {"ok": True, "result": {"items": [dict(ORDINARY)]}}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.json()["withheld_protected"] == 0


def test_designated_text_rendered_into_prose_is_removed_for_a_pass(house, upstream, mint):
    """A door renders entries as text; the entry filter has nothing to see."""
    upstream["result"] = {
        "ok": True,
        "result": "Recent activity:\n- " + SECRET["content"] + "\n- " + ORDINARY["content"],
    }
    r = pass_call(mint(["read"]), "arrive")
    assert r.status_code == 200, r.text
    body = r.json()
    assert SECRET["content"] not in r.text
    assert si.WITHHELD_MARK in body["result"]
    assert ORDINARY["content"] in body["result"]
    assert body["withheld_protected"] == 1


def test_the_error_text_is_certified_for_a_pass_too(house, upstream, mint):
    upstream["result"] = {"ok": False, "error": "could not resolve: " + SECRET["content"]}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert SECRET["content"] not in r.text
    assert si.WITHHELD_MARK in r.json()["error"]


# ── The replay cache must not serve what the filter would drop ──────────────


def test_the_replay_cache_holds_the_filtered_answer_for_a_pass(house, upstream, mint):
    upstream["result"] = {
        "ok": True,
        "result": {"items": [dict(ORDINARY), dict(SECRET, claim_id=SECRET_ID)]},
    }
    token = mint(["read"])
    extra = {"idempotency_key": "pass-k-1"}
    first = pass_call(token, "recall_insights", extra, query="x").json()
    assert first["withheld_protected"] == 1
    replay = pass_call(token, "recall_insights", extra, query="x")
    assert replay.json().get("idempotent_replay") is True, "not a replay; the test proves nothing"
    assert SECRET["content"] not in replay.text, "the cache served the protected record"
    assert len(upstream["seen"]) == 1


def test_a_designation_made_after_the_cache_write_binds_a_pass_replay(house, upstream, mint):
    """The cache lives 24 hours. A record designated after a pass read it with
    an idempotency key must not go on being replayed to that pass."""
    house("")  # nothing designated yet
    upstream["result"] = {"ok": True, "result": {"items": [dict(ORDINARY), dict(SECRET)]}}
    token = mint(["read"])
    extra = {"idempotency_key": "pass-k-late"}
    first = pass_call(token, "recall_insights", extra, query="x")
    assert first.json()["withheld_protected"] == 0
    assert SECRET["content"] in first.text, "fixture: the record was ordinary at first read"

    house(_designation() + "\n")  # the owner designates it now

    replay = pass_call(token, "recall_insights", extra, query="x")
    assert replay.json().get("idempotent_replay") is True, "not a replay; the test proves nothing"
    assert len(upstream["seen"]) == 1
    assert SECRET["content"] not in replay.text, (
        "the replay cache served a record designated after it was written"
    )
    assert replay.json()["withheld_protected"] == 1


# ── Fail closed: when the guard cannot be evaluated, the pass is not served ─


def test_an_unreadable_protected_list_refuses_every_pass_call(house, upstream, mint):
    house('{"action":"protect","claim_id":"' + SECRET_ID + '"}\n{not json at all\n')
    token = mint(["read", "write"])
    for tool, args in (
        ("inspect_claim", {"claim_id": "0" * 64}),
        ("recall_insights", {"query": "x"}),
        ("spiral_status", {}),
        # ...and a write: refusing only reads would leave a write dispatched
        # and then answered 403, so the record lands and the caller is told no.
        ("record_insight", {"content": "c", "domain": "d"}),
    ):
        r = pass_call(token, tool, **args)
        assert r.status_code == 403, f"{tool} was served while the list could not be read"
        assert "could not be read" in r.json()["detail"], tool
    assert upstream["seen"] == [], "a call reached the Stack before being refused"


def test_the_unreadable_list_refusal_names_the_owner_through_the_reader(
    house, upstream, monkeypatch, mint
):
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "she/her/her")
    house("{not json at all\n")
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.status_code == 403
    assert r.json()["detail"].endswith(
        "no call on a scoped pass is served. Mara Quill's protected records are reserved "
        "to her; a guard that cannot tell which records those are refuses rather than guesses."
    )


def test_a_designated_body_that_cannot_be_found_refuses_a_pass_text_read(house, upstream, mint):
    """If a designated id does not resolve to a body, the bridge cannot remove
    from prose what it cannot find, so it refuses and does not dispatch."""
    house.shard.write_text(json.dumps(ORDINARY) + "\n")
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.status_code == 403
    assert "cannot be located" in r.json()["detail"]
    assert upstream["seen"] == [], "a text read was dispatched before it could be certified"


def test_an_unfindable_body_does_not_take_the_structured_tools_from_a_pass(house, upstream, mint):
    house.shard.write_text(json.dumps(ORDINARY) + "\n")
    token = mint(["read", "write"])
    assert pass_call(token, "recall_insights", query="x").status_code == 403
    assert pass_call(token, "spiral_status").status_code == 200
    assert pass_call(token, "record_insight", content="x", domain="d").status_code == 200


def test_an_answer_too_large_to_check_is_withheld_whole_from_a_pass(
    house, upstream, monkeypatch, mint
):
    from sovereign_stack import protected_guard as pg

    monkeypatch.setattr(pg, "_FILTER_MAX_NODES", 5)
    upstream["result"] = {"ok": True, "result": {"items": [dict(ORDINARY) for _ in range(10)]}}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.status_code == 403
    assert "withheld whole" in r.json()["detail"]
    assert ORDINARY["content"] not in r.text


def test_a_pass_tool_nobody_classified_is_refused(house, upstream, monkeypatch, mint):
    """A tool added to a scope tomorrow must not choose its own handling by
    being absent from the table of structured and text-producing tools."""
    monkeypatch.setitem(st.TOOL_SCOPES, "made_up_new_read", "read")
    r = pass_call(mint(["read"]), "made_up_new_read")
    assert r.status_code == 403
    assert "not classified as structured or text-producing" in r.json()["detail"]
    assert upstream["seen"] == []


def test_every_tool_a_pass_can_be_granted_is_classified():
    """Data check on the two tables as they stand: no scope holds a tool the
    guard would refuse at run time for want of a class."""
    missing = sorted(t for t in st.TOOL_SCOPES if si.tool_class(t) is None)
    assert missing == [], f"granted to a scope but not classified: {missing}"


def test_a_machine_with_no_protected_list_serves_a_pass_normally(house, upstream, mint):
    house.path.unlink()
    upstream["result"] = {"ok": True, "result": {"items": [dict(ORDINARY), dict(SECRET)]}}
    r = pass_call(mint(["read"]), "recall_insights", query="x")
    assert r.status_code == 200, r.text
    assert len(r.json()["result"]["items"]) == 2
    assert r.json()["withheld_protected"] == 0


def test_the_list_is_read_fresh_for_every_pass_call(house, upstream, mint):
    house("")
    upstream["result"] = {"ok": True, "result": {"items": [dict(SECRET)]}}
    token = mint(["read"])
    assert pass_call(token, "recall_insights", query="x").json()["withheld_protected"] == 0
    house(_designation() + "\n")
    assert pass_call(token, "recall_insights", query="x").json()["withheld_protected"] == 1


# ── What does not change ────────────────────────────────────────────────────


def test_the_scope_check_still_comes_first(house, upstream, mint):
    """A tool outside the grant is refused as a scope matter, as before."""
    r = pass_call(mint(["read"]), "record_insight", content="c", domain="d")
    assert r.status_code == 403
    assert "outside this session token's grant" in r.json()["detail"]
    assert upstream["seen"] == []


def test_a_pass_write_is_still_stamped_with_its_grant(house, upstream, mint):
    upstream["result"] = {"ok": True, "result": {"recorded": True}}
    r = pass_call(mint(["read", "write"]), "record_insight", content="c", domain="d")
    assert r.status_code == 200, r.text
    ((tool, args),) = upstream["seen"]
    assert tool == "record_insight"
    assert args["session_token_id"]
    assert args["source_instance"] == "made-up-arriving-seat"


def test_the_owners_own_credential_path_is_unchanged(house, upstream):
    """PIN (passes before and after this change). The owner's own credential
    reads the owner's own records; this bridge does not decide otherwise."""
    upstream["result"] = {"ok": True, "result": dict(SECRET)}
    r = TestClient(bridge.app).post(
        "/api/call",
        json={"tool": "inspect_claim", "arguments": {"claim_id": SECRET_ID}},
        headers=_auth(MASTER),
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"]["content"] == SECRET["content"]
    assert "withheld_protected" not in r.json()


def test_a_pass_cannot_use_the_batch_route_at_all(house, upstream, mint):
    """PIN (passes before and after this change). /api/batch runs no per-call
    checks, and that is sound only while nothing below the owner's own
    credential can call it. If batch is ever opened to a pass, each call in it
    needs the whole /api/call sequence."""
    r = TestClient(bridge.app).post(
        "/api/batch",
        json={"calls": [{"tool": "recall_insights", "arguments": {"query": "x"}}]},
        headers=_auth(mint(["read", "write", "session"])),
    )
    assert r.status_code == 403
    assert upstream["seen"] == []


def test_a_credential_context_nobody_recognises_is_refused(house, upstream, monkeypatch):
    """The owner's own credential is the ONLY path that skips the checks, and
    it is recognised by exactly one value (no context at all). A context that
    is neither a seat nor a live pass must not be served as if it were the
    owner's: today no such context can be produced, and this holds the door
    shut if a later change produces one."""
    monkeypatch.setattr(
        bridge, "check_auth_or_seat", lambda *a, **k: {"status": "made-up-state", "scope": []}
    )
    upstream["result"] = {"ok": True, "result": dict(SECRET)}
    r = TestClient(bridge.app).post(
        "/api/call",
        json={"tool": "inspect_claim", "arguments": {"claim_id": SECRET_ID}},
        headers=_auth("svs_" + "x" * 43),
    )
    assert r.status_code == 403, r.text
    assert SECRET["content"] not in r.text
    assert upstream["seen"] == []
