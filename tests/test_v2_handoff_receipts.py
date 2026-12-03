"""Receipts on handoffs (version 2, plan step 8 second part; October's Task 12).

A handoff may carry the same receipts an insight may: the same grammar, checked
the same way at write, and the same refusal of a receipt that points at
nothing, with nothing written. A handoff with no receipts is stored exactly as
before. The landing-path law's named gap ("bridge handoffs carry no receipts
field, so Tier 2 seldom fires for them") is what this closes.

Every test runs on a temporary root with made-up files and entries.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone

import pytest

from sovereign_stack import handoff as handoff_module
from sovereign_stack import provenance as prov
from sovereign_stack import server
from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.spiral import SpiralState

SEAT = "fixture-seat-alpha"
SPIRAL_SESSION = "spiral_20261202_130000"


@pytest.fixture
def stack(tmp_sovereign_root, monkeypatch):
    memory = ExperientialMemory(root=str(tmp_sovereign_root / "chronicle"))
    engine = HandoffEngine(root=str(tmp_sovereign_root))
    monkeypatch.setattr(server, "experiential", memory)
    monkeypatch.setattr(server, "handoff_engine", engine)
    monkeypatch.setattr(server, "spiral_state", SpiralState(session_id=SPIRAL_SESSION))
    monkeypatch.setattr(server, "SPIRAL_STATE_PATH", tmp_sovereign_root / "spiral_state.json")
    return memory, engine


def _made_up_file(tmp_path, text: str = "made-up receipt bytes\n"):
    path = tmp_path / "evidence" / "made_up.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path, hashlib.sha256(text.encode()).hexdigest()


def _handoffs(engine) -> list:
    return sorted(engine.root.glob("*.json"))


def _dispatch(arguments: dict) -> str:
    return asyncio.run(server._dispatch_tool("handoff", arguments))[0].text


def test_a_handoff_with_a_verified_file_receipt_stores_it_stamped(stack, tmp_path):
    _memory, engine = stack
    path, digest = _made_up_file(tmp_path)
    text = _dispatch(
        {
            "note": "made-up pick-up note",
            "source_instance": SEAT,
            "verified_by": [{"kind": "file", "ref": str(path), "sha256": digest}],
        }
    )
    (stored,) = _handoffs(engine)
    record = json.loads(stored.read_text())
    (receipt,) = record["verified_by"]
    assert receipt["checked_at_write"] == "verified"
    assert receipt["ref"] == str(path)
    assert receipt["sha256"] == digest
    assert "receipts: 1 verified, 0 attested" in text


def test_a_claim_receipt_resolves_against_the_chronicle(stack):
    memory, engine = stack
    memory.record_insight("fx-cited", "a made-up cited entry", source_instance=SEAT)
    (row,) = [
        json.loads(line)
        for p in (memory.insights_dir / "fx-cited").glob("*.jsonl")
        for line in p.read_text().splitlines()
    ]
    claim_id = prov.derive_claim_id(row)
    _dispatch(
        {
            "note": "made-up note citing a claim",
            "source_instance": SEAT,
            "verified_by": [{"kind": "claim", "ref": claim_id}],
        }
    )
    (stored,) = _handoffs(engine)
    (receipt,) = json.loads(stored.read_text())["verified_by"]
    assert receipt["checked_at_write"] == "cites"


@pytest.mark.parametrize(
    "receipt",
    [
        {"kind": "file", "ref": "/nonexistent/made-up/never-there.txt", "sha256": "a" * 64},
        {"kind": "claim", "ref": "f" * 64},
        {"kind": "file", "ref": "relative/path.txt"},  # file receipts need sha256
        {"kind": "cmd", "ref": "x", "checked_at_write": "verified"},  # a forged stamp
    ],
)
def test_a_receipt_pointing_at_nothing_is_refused_and_nothing_is_written(stack, receipt):
    _memory, engine = stack
    with pytest.raises(ValueError, match="Handoff rejected"):
        _dispatch({"note": "made-up note", "source_instance": SEAT, "verified_by": [receipt]})
    assert _handoffs(engine) == []


def test_a_handoff_with_no_receipts_is_stored_byte_for_byte_as_before(stack, monkeypatch):
    """The shape and the bytes the 2026-09-05 audit measured: seven keys, in
    this order, json.dumps(indent=2), no verified_by key at all. Since the
    Local Time Law's part 3 (2026-12-02) the timestamp is the owner's local
    time WITH its offset, where it was a naive machine-local time; the seven
    keys, their order and every other byte are as before."""
    from sovereign_stack import instants

    _memory, engine = stack
    fixed = datetime(2026, 12, 2, 18, 0, 0, 123456, tzinfo=timezone.utc)

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.astimezone().replace(tzinfo=None)

    monkeypatch.setenv(instants.LOCAL_TZ_ENV, "America/New_York")
    instants.local_tz.cache_clear()
    monkeypatch.setattr(handoff_module, "datetime", _Fixed)
    _dispatch({"note": "made-up plain note", "source_instance": SEAT, "thread": "fx"})
    (stored,) = _handoffs(engine)
    expected = json.dumps(
        {
            "timestamp": "2026-12-02T13:00:00.123456-05:00",
            "source_instance": SEAT,
            "source_session_id": SPIRAL_SESSION,
            "thread": "fx",
            "note": "made-up plain note",
            "consumed_at": None,
            "consumed_by": None,
        },
        indent=2,
    )
    assert stored.read_bytes() == expected.encode()
    instants.local_tz.cache_clear()


def test_the_engine_takes_receipts_directly(tmp_sovereign_root, tmp_path):
    engine = HandoffEngine(root=str(tmp_sovereign_root))
    path, digest = _made_up_file(tmp_path, "other made-up bytes\n")
    record = engine.write(
        note="made-up engine note",
        source_instance=SEAT,
        source_session_id="s",
        verified_by=[{"kind": "file", "ref": str(path), "sha256": "0" * 64}],
    )
    (receipt,) = record["verified_by"]
    # A hash that does not match is recordable and stamped, as on an insight.
    assert receipt["checked_at_write"] == "mismatch"


def test_the_handoff_schema_declares_verified_by():
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    prop = tools["handoff"].inputSchema["properties"]["verified_by"]
    assert prop["type"] == "array"
    assert "verified_by" not in tools["handoff"].inputSchema["required"]


def test_both_drains_count_handoff_among_the_verified_by_targets():
    from bridge_core.pending_writes import VERIFIED_BY_TARGETS as core
    from openai_bridge.pending_writes import VERIFIED_BY_TARGETS as oai

    assert core == oai == frozenset({"record_insight", "handoff"})
