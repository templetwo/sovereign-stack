"""An author on every write (version 2, plan step 8 second part; October's Task 11).

Every path that writes to the record either carries the caller's name through,
or says plainly in what it stores that no author was given. Nothing that is
accepted today is refused: a seat that names nobody still writes, and the entry
says so in one separate key, ``no_author``. The marker is never written into
``source_instance``, ``content``, ``domain`` or ``timestamp``: the first is
what the heartbeat's attribution census counts as a name, and the last three
are the claim id's preimage.

Two values only:
  "no author was given"          the call named nobody at all;
  "the name given names nobody"  the call named a placeholder ("unknown",
                                 "test", ... handoff.NON_IDENTIFYING_CONSUMERS),
                                 which is kept as given beside the marker.

Every test here runs on a temporary root with made-up entries.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from sovereign_stack import ground, provenance_tools, server
from sovereign_stack import provenance as prov
from sovereign_stack.dispatch_context import reset_caller_seat, set_caller_seat
from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.spiral import SpiralState

GIVEN_NONE = "no author was given"
NAMES_NOBODY = "the name given names nobody"
SEAT = "fixture-seat-alpha"
SPIRAL_SESSION = "spiral_20261202_120000"


@pytest.fixture
def mem(tmp_sovereign_root, monkeypatch):
    memory = ExperientialMemory(root=str(tmp_sovereign_root / "chronicle"))
    monkeypatch.setattr(server, "experiential", memory)
    monkeypatch.setattr(server, "handoff_engine", HandoffEngine(root=str(tmp_sovereign_root)))
    monkeypatch.setattr(server, "spiral_state", SpiralState(session_id=SPIRAL_SESSION))
    monkeypatch.setattr(server, "SPIRAL_STATE_PATH", tmp_sovereign_root / "spiral_state.json")
    return memory


def _rows(paths) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(paths):
        rows += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return rows


def _insights(memory, domain) -> list[dict]:
    return _rows((memory.insights_dir / domain).rglob("*.jsonl"))


def _dispatch(name: str, arguments: dict) -> str:
    return asyncio.run(server._dispatch_tool(name, arguments))[0].text


def _with_seat(seat: str, call):
    token = set_caller_seat(seat)
    try:
        return call()
    finally:
        reset_caller_seat(token)


# ── record_insight ───────────────────────────────────────────────────────────


def test_record_insight_with_no_name_says_no_author_was_given(mem):
    _dispatch("record_insight", {"content": "made-up insight one", "domain": "fx-authors"})
    (row,) = _insights(mem, "fx-authors")
    assert "source_instance" not in row
    assert row["no_author"] == GIVEN_NONE


def test_record_insight_with_a_name_stores_the_name_and_no_marker(mem):
    _dispatch(
        "record_insight",
        {"content": "made-up insight two", "domain": "fx-authors", "source_instance": SEAT},
    )
    (row,) = _insights(mem, "fx-authors")
    assert row["source_instance"] == SEAT
    assert "no_author" not in row


def test_record_insight_with_a_placeholder_keeps_it_and_says_it_names_nobody(mem):
    _dispatch(
        "record_insight",
        {"content": "made-up insight three", "domain": "fx-authors", "source_instance": "unknown"},
    )
    (row,) = _insights(mem, "fx-authors")
    assert row["source_instance"] == "unknown"
    assert row["no_author"] == NAMES_NOBODY


def test_a_name_that_only_looks_like_a_placeholder_names_nobody(mem):
    """handoff.is_placeholder_name's rule (full-width letters fold to
    "unknown"): the name is kept as given and marked."""
    lookalike = "\uff35\uff2e\uff2b\uff2e\uff2f\uff37\uff2e"
    _dispatch(
        "record_insight",
        {"content": "made-up insight five", "domain": "fx-authors", "source_instance": lookalike},
    )
    (row,) = _insights(mem, "fx-authors")
    assert row["source_instance"] == lookalike
    assert row["no_author"] == NAMES_NOBODY


def test_record_insight_marker_reaches_the_supersession_ledger(mem):
    _dispatch("record_insight", {"content": "made-up first claim", "domain": "fx-led"})
    (first,) = _insights(mem, "fx-led")
    first_id = prov.derive_claim_id(first)
    _dispatch(
        "record_insight",
        {
            "content": "made-up second claim",
            "domain": "fx-led",
            "supersedes": [first_id],
            "carry_forward_summary": "the first still teaches the shape",
        },
    )
    (record,) = prov.load_supersessions(mem.supersessions_path)
    assert record["by"] == ""
    assert record["no_author"] == GIVEN_NONE


# ── close_session ────────────────────────────────────────────────────────────


def test_close_session_with_no_name_stores_no_unknown(mem):
    text = _dispatch(
        "close_session",
        {"what_i_learned": "made-up learning", "what_surprised_me": "made-up surprise"},
    )
    rows = _insights(mem, "reflection") + _insights(mem, "surprise")
    assert len(rows) == 2
    for row in rows:
        assert "source_instance" not in row, row
        assert row["no_author"] == GIVEN_NONE
    assert "Instance: unknown" not in text


def test_close_session_with_a_name_stores_it(mem):
    _dispatch(
        "close_session",
        {
            "what_i_learned": "made-up learning",
            "what_surprised_me": "made-up surprise",
            "source_instance": SEAT,
        },
    )
    rows = _insights(mem, "reflection") + _insights(mem, "surprise")
    assert len(rows) == 2
    for row in rows:
        assert row["source_instance"] == SEAT
        assert "no_author" not in row


# ── record_learning (no source_instance argument: the seat the transport set) ─


def test_record_learning_with_no_seat_says_no_author_was_given(mem):
    _dispatch(
        "record_learning",
        {"what_happened": "made-up event", "what_learned": "made-up lesson", "applies_to": "fx"},
    )
    (row,) = _rows([mem.learnings_dir / "fx.jsonl"])
    assert "source_instance" not in row
    assert row["no_author"] == GIVEN_NONE


def test_record_learning_with_a_transport_seat_stores_the_seat(mem):
    _with_seat(
        f"seat:{SEAT}",
        lambda: _dispatch(
            "record_learning",
            {
                "what_happened": "made-up event",
                "what_learned": "made-up lesson",
                "applies_to": "fx",
            },
        ),
    )
    (row,) = _rows([mem.learnings_dir / "fx.jsonl"])
    assert row["source_instance"] == SEAT
    assert "no_author" not in row


# ── record_open_thread ───────────────────────────────────────────────────────


def test_record_open_thread_with_no_name_says_no_author_was_given(mem):
    _dispatch("record_open_thread", {"question": "made-up question?", "domain": "fx-threads"})
    (row,) = _rows([mem.threads_dir / "fx-threads.jsonl"])
    assert "source_instance" not in row
    assert row["no_author"] == GIVEN_NONE


def test_record_open_thread_with_a_name_stores_it(mem):
    _dispatch(
        "record_open_thread",
        {"question": "made-up question?", "domain": "fx-threads", "source_instance": SEAT},
    )
    (row,) = _rows([mem.threads_dir / "fx-threads.jsonl"])
    assert row["source_instance"] == SEAT
    assert "no_author" not in row


# ── resolve_thread_by_id ─────────────────────────────────────────────────────


def _resolve(memory, **extra) -> dict:
    memory.record_open_thread("made-up open question?", domain="fx-resolve", source_instance=SEAT)
    (thread,) = _rows([memory.threads_dir / "fx-resolve.jsonl"])
    _dispatch(
        "resolve_thread_by_id",
        {"thread_id": thread["thread_id"], "resolution": "made-up answer", **extra},
    )
    (row,) = [
        r
        for r in _insights(memory, "fx-resolve")
        if r.get("resolved_thread_id") == thread["thread_id"]
    ]
    return row


def test_resolve_thread_by_id_with_no_name_says_no_author_was_given(mem):
    row = _resolve(mem)
    assert "source_instance" not in row
    assert row["no_author"] == GIVEN_NONE


def test_resolve_thread_by_id_with_a_name_stores_it(mem):
    row = _resolve(mem, source_instance=SEAT)
    assert row["source_instance"] == SEAT
    assert "no_author" not in row


# ── thread_touch ─────────────────────────────────────────────────────────────


def test_thread_touch_with_no_instance_says_no_author_was_given(mem):
    _dispatch("thread_touch", {"thread_id": "thread_fixture", "note": "made-up touch"})
    (row,) = _rows([mem.thread_touches_file])
    assert row["instance_id"] == ""
    assert row["no_author"] == GIVEN_NONE


def test_thread_touch_with_an_instance_stores_it(mem):
    _dispatch(
        "thread_touch",
        {"thread_id": "thread_fixture", "note": "made-up touch", "instance_id": SEAT},
    )
    (row,) = _rows([mem.thread_touches_file])
    assert row["instance_id"] == SEAT
    assert "no_author" not in row


def test_thread_touch_over_the_seat_header_takes_the_seat_name(mem):
    """The review's note: a seat-socket call arrives with the seat the bridge
    verified on its X-Sovereign-Seat session. With no instance_id the touch
    carries that seat, through the real header path, and no marker."""
    from sovereign_stack import sse_server

    scope = {
        "type": "http",
        "path": "/sse",
        "method": "GET",
        "headers": [(b"x-sovereign-seat", SEAT.encode())],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
    }
    with sse_server.caller_seat_for_session(scope) as seat:
        assert seat == f"seat:{SEAT}"
        _dispatch("thread_touch", {"thread_id": "thread_fixture", "note": "made-up touch"})
    (row,) = _rows([mem.thread_touches_file])
    assert row["instance_id"] == SEAT
    assert "no_author" not in row


def test_thread_touch_with_a_seat_and_a_name_keeps_the_callers_name(mem):
    _with_seat(
        f"seat:{SEAT}",
        lambda: _dispatch(
            "thread_touch",
            {
                "thread_id": "thread_fixture",
                "note": "made-up touch",
                "instance_id": "named-by-caller",
            },
        ),
    )
    (row,) = _rows([mem.thread_touches_file])
    assert row["instance_id"] == "named-by-caller"
    assert "no_author" not in row


def test_thread_touch_from_a_raw_client_with_no_seat_still_says_no_author(mem):
    """No transport seat: the server's own fill (seat:<spiral session>) is not
    an author and must not be stamped; the marker stands."""
    _dispatch("thread_touch", {"thread_id": "thread_fixture", "note": "made-up touch"})
    (row,) = _rows([mem.thread_touches_file])
    assert row["instance_id"] == ""
    assert SPIRAL_SESSION not in json.dumps(row)
    assert row["no_author"] == GIVEN_NONE


# ── record_catch (no author argument at all) ─────────────────────────────────


def test_record_catch_says_no_author_was_given(tmp_sovereign_root):
    root = tmp_sovereign_root / "chronicle"
    text = ground.record_catch(
        caught="a made-up slip",
        caught_by="fixture-catcher",
        direction="self",
        occurred_at="2026-12-02T12:00:00+00:00",
        would_have_cost="a made-up cost",
        actual_cost="none",
        content="a made-up catch",
        verified_by=[{"kind": "cmd", "ref": "fixture receipt"}],
        chronicle_root=root,
    )
    assert text.startswith("⚓ Catch recorded"), text
    (row,) = _rows((root / "insights").rglob("*.jsonl"))
    assert "source_instance" not in row
    assert row["no_author"] == GIVEN_NONE


# ── supersede_insight (ledger `by`) ──────────────────────────────────────────


def _two_claims(root):
    memory = ExperientialMemory(root=str(root))
    memory.record_insight("fx-sup", "made-up predecessor", source_instance=SEAT)
    memory.record_insight("fx-sup", "made-up successor", source_instance=SEAT)
    first, second = _rows((root / "insights" / "fx-sup").rglob("*.jsonl"))
    return prov.derive_claim_id(first), prov.derive_claim_id(second)


@pytest.mark.parametrize(
    "by, expected", [("", GIVEN_NONE), ("unknown", NAMES_NOBODY), (SEAT, None)]
)
def test_supersede_insight_ledger_says_when_no_author_was_given(tmp_sovereign_root, by, expected):
    root = tmp_sovereign_root / "chronicle"
    pred, succ = _two_claims(root)
    ledger = root / "supersessions.jsonl"
    record = provenance_tools.supersede_insight(
        predecessor_id=pred,
        successor_id=succ,
        carry_forward_summary="made-up carry",
        by=by,
        chronicle_root=root,
        ledger_path=ledger,
    )
    (stored,) = prov.load_supersessions(ledger)
    assert stored["by"] == by
    assert stored.get("no_author") == expected
    assert record.get("no_author") == expected


# ── the Ring-2 drains carry the proposer's name into record_open_thread ──────


def test_drains_pass_the_proposer_name_to_record_open_thread():
    from bridge_core.pending_writes import PROVENANCE_PASSTHROUGH_TARGETS as core
    from openai_bridge.pending_writes import PROVENANCE_PASSTHROUGH_TARGETS as oai

    assert "record_open_thread" in core
    assert core == oai


# ── the claim id does not move ───────────────────────────────────────────────


def test_the_marker_is_outside_the_claim_id_preimage(mem):
    made_up = {
        "timestamp": "2026-12-02T17:00:00+00:00",
        "domain": "fx-claim",
        "content": "a made-up entry",
        "layer": "hypothesis",
    }
    before = prov.derive_claim_id(made_up)
    after = prov.derive_claim_id({**made_up, "no_author": GIVEN_NONE})
    assert before == after
    # And on a written entry: the id the store derives is the id of its
    # identity triple alone.
    _dispatch("record_insight", {"content": "made-up insight four", "domain": "fx-claim"})
    (row,) = _insights(mem, "fx-claim")
    triple = {k: row[k] for k in ("timestamp", "domain", "content")}
    assert prov.derive_claim_id(row) == prov.derive_claim_id(triple)
