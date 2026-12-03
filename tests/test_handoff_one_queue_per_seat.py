"""One handoff queue per seat, whatever spelling the seat used on one call.

Version 2 (2026-12-02; plan 2's Tasks 1 and 4, carried by
the owner's note R3 of 2026-12-01). A seat that signed a handoff under one
spelling and read its queue under another saw the handoff again, because the
ledger compared names as exact text. Now:

* a GENERAL RULE in code (handoff.seat_key) says two names are the same seat
  when they are the same text after Unicode normalisation (NFKC), case folding
  and collapsing runs of white space;
* anything a house needs beyond that (one seat that has signed with several
  decorated names) lives in the OWNER'S SETTINGS, owner.json `seat_spellings`,
  never in code;
* the rule is applied when a queue is READ; the ledger keeps every row as it
  was written.

Every name here is made up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sovereign_stack.handoff import HandoffEngine


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "made-up-root"
    r.mkdir()
    monkeypatch.setenv("SOVEREIGN_ROOT", str(r))
    return r


@pytest.fixture
def engine(root):
    return HandoffEngine(str(root))


def _write(engine, note="a made-up note", who="made-up-author"):
    rec = engine.write(note=note, source_instance=who, source_session_id="s1", thread="general")
    return rec["_path"]


def _settings(root: Path, spellings) -> None:
    (root / "owner.json").write_text(json.dumps({"seat_spellings": spellings}))


def test_two_spellings_of_one_seat_read_one_queue(engine):
    p = _write(engine)
    engine.sign(p, "Lantern Desk")
    assert engine.unsigned_by("  lantern   desk ") == []
    assert engine.unsigned_by("LANTERN DESK") == []
    assert engine.unsigned_by_count("lantern desk") == 0


def test_two_different_seats_do_not_share_a_queue(engine):
    p = _write(engine)
    engine.sign(p, "lantern-desk-a")
    assert [r["_path"] for r in engine.unsigned_by("lantern-desk-b")] == [p]
    # the general rule is narrow: punctuation is part of the name
    assert [r["_path"] for r in engine.unsigned_by("lantern desk a")] == [p]


def test_the_owners_map_joins_decorated_spellings(engine, root):
    _settings(root, {"Lantern desk, model-x (terminal)": "lantern-desk"})
    p = _write(engine)
    engine.sign(p, "Lantern desk, model-x (terminal)")
    assert engine.unsigned_by("lantern-desk") == []
    # the map's key is read through the general rule too
    q = _write(engine, note="a second made-up note")
    engine.sign(q, "lantern-desk")
    assert engine.unsigned_by("LANTERN DESK, MODEL-X (terminal)") == []
    # a spelling nobody mapped keeps its own queue
    assert {r["_path"] for r in engine.unsigned_by("lantern desk, model-y")} == {p, q}


@pytest.mark.parametrize(
    "spellings,stamped",
    [
        ({"unknown": "lantern-desk"}, "unknown"),  # placeholder as the spelling
        ({"lantern-desk": "test"}, "test"),  # placeholder as the seat
    ],
)
def test_the_map_cannot_make_a_placeholder_count_as_a_seat(engine, root, spellings, stamped):
    """A map entry naming a placeholder on either side is dropped, so the
    handoffs stamped with a placeholder never count as a real seat's."""
    _settings(root, spellings)
    p = _write(engine)
    data = json.loads(Path(p).read_text())
    data["consumed_by"] = stamped
    Path(p).write_text(json.dumps(data))
    assert [r["_path"] for r in engine.unsigned_by("lantern-desk")] == [p]


@pytest.mark.parametrize("signer", ["seat-one", "seat-two"])
@pytest.mark.parametrize("first", ["seat-one", "seat-two"])
def test_an_ambiguous_map_entry_is_dropped(engine, root, first, signer):
    """ "desk one" is sent to two seats; neither mapping is used, whichever
    order the file lists them in, so "desk one" is its own seat."""
    second = "seat-two" if first == "seat-one" else "seat-one"
    _settings(root, {"Desk One": first, "desk one": second})
    p = _write(engine)
    engine.sign(p, signer)
    assert [r["_path"] for r in engine.unsigned_by("desk one")] == [p]


def test_legacy_consumed_by_reads_through_the_same_rule(engine):
    p = _write(engine)
    data = json.loads(Path(p).read_text())
    data["consumed_by"] = "Lantern Desk"
    Path(p).write_text(json.dumps(data))
    assert engine.unsigned_by("lantern desk") == []
    assert [r["_path"] for r in engine.unsigned_by("another desk")] == [p]


def test_reading_a_queue_rewrites_nothing(engine, root):
    _settings(root, {"Lantern desk, model-x": "lantern-desk"})
    p = _write(engine)
    engine.sign(p, "Lantern desk, model-x")
    ledger = engine.root / engine.SIGNATURES_LOG
    before = ledger.read_bytes()
    files_before = {f.name: f.read_bytes() for f in engine.root.glob("*.json")}
    engine.unsigned_by("lantern-desk")
    engine.unsigned_by_count("LANTERN DESK, MODEL-X")
    assert ledger.read_bytes() == before
    assert {f.name: f.read_bytes() for f in engine.root.glob("*.json")} == files_before
    assert [json.loads(x)["signer"] for x in before.decode().splitlines()] == [
        "Lantern desk, model-x"
    ]


def test_a_broken_settings_file_falls_back_to_the_general_rule(engine, root):
    (root / "owner.json").write_text("{not json")
    p = _write(engine)
    engine.sign(p, "Lantern Desk")
    assert engine.unsigned_by("lantern desk") == []


@pytest.mark.parametrize(
    "a,b",
    [
        ("Lantern Desk", "lantern desk"),
        ("lantern\tdesk", "lantern desk"),
        ("ｌａｎｔｅｒｎ", "lantern"),  # full-width letters, NFKC
        ("STRASSE", "straße"),  # case folding, not lower()
    ],
)
def test_seat_key_general_rule(a, b):
    from sovereign_stack.handoff import seat_key

    assert seat_key(a) == seat_key(b)


@pytest.mark.parametrize("a,b", [("desk-a", "desk-b"), ("desk-1", "desk 1"), ("desk.a", "desk-a")])
def test_seat_key_keeps_different_names_apart(a, b):
    from sovereign_stack.handoff import seat_key

    assert seat_key(a) != seat_key(b)


# ── A NAME THAT ONLY LOOKS LIKE A PLACEHOLDER IS ONE (review note 1, 2026-12-02)
#
# The reader check compared `.lower()`; the general rule folds further (NFKC,
# case folding). So a reader whose name folds to a placeholder passed the check
# and then counted every old handoff stamped with that placeholder as its own.
# Now such a name is a placeholder everywhere the plain one is.

LOOK_ALIKES = [
    "ＵＮＫＮＯＷＮ",  # full-width letters spelling unknown
    "  ｔｅｓｔ ",  # full-width test, padded
    "n／a",  # a full-width slash
    "  Ｕｎｋｎｏｗｎ  ",  # case and padding together
]


@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_a_look_alike_reader_is_refused_like_the_placeholder(engine, name):
    p = _write(engine)
    with pytest.raises(ValueError):
        engine.unsigned_by("unknown")  # what the plain placeholder gets
    with pytest.raises(ValueError):
        engine.unsigned_by(name)
    with pytest.raises(ValueError):
        engine.unsigned_by_count(name)
    with pytest.raises(ValueError):
        engine.sign(p, name)


@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_a_look_alike_is_a_placeholder_at_the_doors(tmp_path, name):
    from sovereign_stack.aperture import _unsigned_by_reader
    from sovereign_stack.handoff import is_placeholder_name
    from sovereign_stack.witness import is_placeholder_reader

    HandoffEngine(str(tmp_path))
    assert is_placeholder_name(name) and is_placeholder_reader(name)
    assert _unsigned_by_reader(tmp_path, name) is None
    assert _unsigned_by_reader(tmp_path, "unknown") is None


@pytest.mark.parametrize("stamp", ["unknown", "test", "n/a"])
def test_a_placeholder_stamp_is_read_by_no_real_seat(engine, stamp):
    """Old rows written before the reader check (a consumed_by and a raw
    signature row naming a placeholder) count as read by nobody."""
    p = _write(engine)
    data = json.loads(Path(p).read_text())
    data["consumed_by"] = stamp
    Path(p).write_text(json.dumps(data))
    with open(engine.root / engine.SIGNATURES_LOG, "a") as fh:
        fh.write(json.dumps({"handoff_id": Path(p).name, "signer": stamp}) + "\n")
    for seat in ("lantern-desk", "Lantern Desk", "another made-up seat"):
        assert [r["_path"] for r in engine.unsigned_by(seat)] == [p]
