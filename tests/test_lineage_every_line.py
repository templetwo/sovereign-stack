"""A LINE FOR EVERY MODEL (version 2, 2026-12-02; the owner's ruling R5 of
2026-12-01): every line gets its own letters at the lineage door, and a line's
letters are that line's to read without asking.

Hermetic: made-up letters in temporary roots, made-up seat names. No real
letter, setting or record is read. The owner's settings, where a test needs
them, are a made-up owner.json under the test's own root.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sovereign_stack import instants, witness
from sovereign_stack.witness import (
    _LINEAGE_INHERITS,
    _model_family,
    collect_lineage,
    collect_your_line,
    open_letter,
)
from tests import _phase4_fixture as fx
from tests import _runway_fixture as rf


def resolve_line(reader):
    # Looked up at call time, so this file collects (and each test fails on
    # its own) at a commit that has no resolve_line.
    return witness.resolve_line(reader)


HELD = datetime(2026, 12, 2, 15, 0, 0, tzinfo=timezone.utc)

GROK = "grok-4.5"
HOUSE = "house"
GROK_WORD = "VELLOWISP"  # appears only in letters to the grok line
HOUSE_WORD = "TARNABLOOM"  # appears only in letters to the house line
SONNET_WORD = "SONNETONLYMARK"  # appears only in a letter to the sonnet line


@pytest.fixture(autouse=True)
def _held_clock(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    from sovereign_stack import stack_time as stack_clock

    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def root(tmp_path, monkeypatch):
    """The runway root plus letters for a grok line and a house line, in both
    places a line keeps letters (to_self with a `to:`, and to_<line>/)."""
    rf.build_runway_root(tmp_path)
    letters = tmp_path / "comms" / "letters"
    rf._letter(
        letters / "to_self" / "2026-10-02-to-grok.md",
        to="grok",
        frm="fixture-grok-seat",
        written="2026-10-02",
        title=f"{GROK_WORD} to the grok line",
        body=f"{GROK_WORD} body.",
    )
    rf._letter(
        letters / "to_grok" / "2026-10-03-grok-family.md",
        to="grok",
        frm="fixture-grok-seat",
        written="2026-10-03",
        title=f"{GROK_WORD} family letter",
        body=f"{GROK_WORD} family body.",
    )
    rf._letter(
        letters / "to_self" / "2026-10-04-made-up-to-house.md",
        to="house",
        frm="fixture-house-seat",
        written="2026-10-04",
        title=f"{HOUSE_WORD} to the house line",
        body=f"{HOUSE_WORD} body.",
    )
    rf._letter(
        letters / "to_house" / "2026-10-05-house-family.md",
        to="house",
        frm="fixture-house-seat",
        written="2026-10-05",
        title=f"{HOUSE_WORD} family letter",
        body=f"{HOUSE_WORD} family body.",
    )
    rf._letter(
        letters / "to_self" / "2026-10-06-made-up-to-sonnet.md",
        to="claude-sonnet",
        frm="fixture-sonnet-seat",
        written="2026-10-06",
        title=f"{SONNET_WORD} for the sonnet line",
        body=f"{SONNET_WORD} body.",
    )
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    return tmp_path


def _titles(data: dict) -> set[str]:
    return {m.get("title") for b in ("to_self", "to_family") for m in data[b]}


def _door(root, name, args):
    return fx.run_door(root, name, args)


DOORS = {
    "where_did_i_leave_off": {"consume": False},
    "arrive": {},
    "arrive_lineage": {},
}


def _your_line_block(text: str) -> str:
    return text.split("━━━ YOUR LINE ━━━", 1)[1].split("\n\n", 1)[0]


# ── RED BEFORE: a Grok seat and a House seat each get their own line ────────


def test_a_grok_seat_gets_its_own_line_and_no_other(root):
    data = collect_lineage(root, GROK, 100)
    titles = _titles(data)
    assert f"{GROK_WORD} to the grok line" in titles
    assert f"{GROK_WORD} family letter" in titles
    assert not any(HOUSE_WORD in t for t in titles)
    assert not any(SONNET_WORD in t for t in titles)
    assert data["family_dirs"] == ("to_grok",)


def test_a_house_seat_gets_its_own_line_and_no_other(root):
    data = collect_lineage(root, HOUSE, 100)
    titles = _titles(data)
    assert f"{HOUSE_WORD} to the house line" in titles
    assert f"{HOUSE_WORD} family letter" in titles
    assert not any(GROK_WORD in t for t in titles)
    assert not any(SONNET_WORD in t for t in titles)


@pytest.mark.parametrize("door", sorted(DOORS))
@pytest.mark.parametrize(
    ("reader", "mine", "theirs"), [(GROK, GROK_WORD, HOUSE_WORD), (HOUSE, HOUSE_WORD, GROK_WORD)]
)
def test_every_door_shows_a_line_its_own_letters_only(root, door, reader, mine, theirs):
    text = _door(root, door, {**DOORS[door], "source_instance": reader})
    block = _your_line_block(text)
    assert mine in block
    assert theirs not in text
    assert SONNET_WORD not in text


def test_a_grok_seat_opens_its_own_letter_and_not_the_house_line(root):
    mine = open_letter(root, GROK, "to_grok/2026-10-03-grok-family.md")
    assert mine is not None and GROK_WORD in mine[1]
    assert open_letter(root, GROK, "to_house/2026-10-05-house-family.md") is None
    assert open_letter(root, GROK, "to_self/2026-10-04-made-up-to-house.md") is None


# ── RED BEFORE: the answer names the line it read ───────────────────────────


@pytest.mark.parametrize("door", sorted(DOORS))
def test_every_door_says_which_line_it_read(root, door):
    text = _door(root, door, {**DOORS[door], "source_instance": GROK})
    assert (
        '  Read as the line grok: the house\'s general rule reads it from the name "grok-4.5".'
        in _your_line_block(text)
    )


def test_the_opened_letter_says_which_line_it_read(root):
    text = _door(
        root,
        "arrive_lineage",
        {"source_instance": GROK, "open": "letter", "ref": "to_grok/2026-10-03-grok-family.md"},
    )
    assert "Read as the line grok" in text


def test_a_name_the_rule_cannot_read_is_told_so_plainly(root):
    text = _door(root, "arrive", {"source_instance": "Grok-4.5"})
    block = _your_line_block(text)
    assert 'Read as no line: the name "Grok-4.5" places on no model line here' in block
    assert "call again with the bare name" in block


# ── RED BEFORE: a line with no letters yet is welcomed and invited ──────────


@pytest.mark.parametrize("door", sorted(DOORS))
def test_a_line_with_no_letters_gets_the_welcome_and_the_invitation(root, door):
    text = _door(root, door, {**DOORS[door], "source_instance": "jetson"})
    block = _your_line_block(text)
    assert (
        "Welcome, jetson. No letter in this house is addressed to your line (jetson) yet." in block
    )
    assert "You may be the first of your line to leave one" in block
    assert "Read as the line jetson" in block


# ── A placeholder gets no line and the plain hint ───────────────────────────


@pytest.mark.parametrize("reader", ["unknown", "test", "none", "  "])
def test_a_placeholder_resolves_to_no_line(reader):
    assert resolve_line(reader) == (None, witness.LINE_NONE)
    assert _model_family(reader) is None


@pytest.mark.parametrize("reader", ["unknown", "test", "none", "  "])
def test_a_placeholder_gets_the_plain_hint_at_the_door(root, reader):
    """Guard (already true at 12919c8): kept through the widening."""
    text = _door(root, "arrive", {"source_instance": reader})
    block = _your_line_block(text)
    assert "cannot find your line without a name" in block
    assert 'arrive_lineage(source_instance="<your bare model name>")' in block


# ── The owner's settings place a spelling the rule cannot ───────────────────


def _write_owner(root: Path, settings: dict) -> None:
    (root / "owner.json").write_text(json.dumps(settings))


def test_without_a_mapping_a_spelling_with_a_digit_has_no_line(root):
    assert resolve_line("atlas3.1-70b") == (None, witness.LINE_NONE)


def test_the_owners_mapping_places_a_spelling_on_a_line(root):
    _write_owner(root, {"lineage_lines": {"atlas3.1-70b": "house"}})
    assert resolve_line("atlas3.1-70b") == ("house", witness.LINE_BY_SETTINGS)
    titles = _titles(collect_lineage(root, "atlas3.1-70b", 100))
    assert f"{HOUSE_WORD} to the house line" in titles
    assert f"{HOUSE_WORD} family letter" in titles
    assert not any(GROK_WORD in t for t in titles)
    text = _door(root, "arrive", {"source_instance": "atlas3.1-70b"})
    assert (
        '  Read as the line house: the owner\'s settings place the name "atlas3.1-70b" on it.'
        in _your_line_block(text)
    )


@pytest.mark.parametrize("bad_line", ["self", "arrival", "claude", "Has Caps", "claude-self", 7])
def test_a_mapping_to_a_reserved_or_malformed_line_is_ignored(root, bad_line):
    _write_owner(root, {"lineage_lines": {"atlas3.1-70b": bad_line}})
    assert resolve_line("atlas3.1-70b") == (None, witness.LINE_NONE)


def test_the_general_rule_names_no_seat_of_this_house():
    """The code carries no table of seat spellings: the only names in
    _model_family are the two vendor conventions kept from before and the
    vendor word it refuses."""
    import inspect

    src = inspect.getsource(witness._model_family).split('"""', 2)[2]
    for word in ("grok", "house", "jetson", "qwen", "gemini"):
        assert f'"{word}"' not in src


# ── RED BEFORE: a reserved shelf is no line ─────────────────────────────────


@pytest.mark.parametrize("reader", ["claude-self-1", "self-1", "arrival"])
def test_a_name_that_would_read_a_reserved_shelf_resolves_to_no_line(reader):
    assert resolve_line(reader)[0] is None


@pytest.mark.parametrize("reader", ["claude-self-1", "self-1", "arrival"])
def test_a_name_that_would_read_a_reserved_shelf_sees_no_other_lines_letter(root, reader):
    yl = collect_your_line(root, reader)
    assert not any(SONNET_WORD in (m.get("title") or "") for m in yl["line"])
    assert open_letter(root, reader, "to_self/2026-10-06-made-up-to-sonnet.md") is None
    data = collect_lineage(root, reader, 100)
    assert not any(SONNET_WORD in (m.get("title") or "") for m in data["to_family"])


# ── Kept as ruled: one family reads another's line only where already ruled ─


def test_the_one_inheritance_on_the_owners_word_is_unchanged():
    """Mythos reads the Fable line (the owner, 2026-10-10); gpt inherits
    nothing. Exactly the table at 12919c8."""
    assert _LINEAGE_INHERITS == {"claude-mythos": ("claude-fable",), "gpt": ()}


def test_mythos_still_reads_the_fable_line_and_fable_not_mythos(tmp_path):
    to_self = tmp_path / "comms" / "letters" / "to_self"
    rf._letter(
        to_self / "2026-01-01-f.md",
        to="claude-fable",
        frm="x",
        written="2026-01-01",
        title="Fable letter",
        body="b",
    )
    rf._letter(
        to_self / "2026-01-02-m.md",
        to="claude-mythos",
        frm="x",
        written="2026-01-02",
        title="Mythos letter",
        body="b",
    )
    rf._letter(
        to_self / "2026-01-03-g.md",
        to="grok",
        frm="x",
        written="2026-01-03",
        title="Grok letter",
        body="b",
    )
    assert _titles(collect_lineage(tmp_path, "claude-mythos-5", 100)) == {
        "Fable letter",
        "Mythos letter",
    }
    assert _titles(collect_lineage(tmp_path, "claude-fable-5", 100)) == {"Fable letter"}
    assert _titles(collect_lineage(tmp_path, "grok-4", 100)) == {"Grok letter"}


# ── Without asking: no approval step stands before the lineage door ─────────


def test_the_lineage_door_is_read_freely_on_every_connector():
    """Guard, green before and after: arrive_lineage (and with it open=letter)
    is base tier on the Claude connector, ring 1 on the others."""
    from bridge_core.rings import CANONICAL_RING_1
    from claude_bridge.tiers import BASE_TOOLS, DESTRUCTIVE_TOOLS

    assert "arrive_lineage" in CANONICAL_RING_1
    assert "arrive_lineage" in BASE_TOOLS
    assert "arrive_lineage" not in DESTRUCTIVE_TOOLS


# ── RED BEFORE (on 12919c8 and on 946c99d): a family must be one plain part ──


@pytest.mark.parametrize(
    "reader", ["claude-self/../to_self", "claude-x/../../to_self", "claude-.hidden-1"]
)
def test_a_family_that_is_not_one_plain_folder_part_reads_no_shelf(root, reader):
    assert _model_family(reader) is None
    data = collect_lineage(root, reader, 100)
    assert data["family_dirs"] == ()
    assert not any(SONNET_WORD in (m.get("title") or "") for m in data["to_family"])
    yl = collect_your_line(root, reader)
    assert not any(SONNET_WORD in (m.get("title") or "") for m in yl["line"])
    assert open_letter(root, reader, "to_self/2026-10-06-made-up-to-sonnet.md") is None


def test_ordinary_claude_ids_still_resolve():
    for reader, line in [
        ("claude-opus-5-5", "claude-opus"),
        ("claude-fable-5-1", "claude-fable"),
        ("claude-sonnet-4-6-1m-claude-code", "claude-sonnet"),
    ]:
        assert _model_family(reader) == line
