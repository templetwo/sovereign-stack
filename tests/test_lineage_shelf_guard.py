"""THE SHELF GUARD (found by the first review of the version 2 lineage build,
2026-12-02). A line's family folder is to_<family part>, read with no reader
filter. On a disk that does not tell case apart (this machine's default, and
APFS's), a family part such as 'Self' named the folder to_Self, which IS the
to_self shelf: every line's letters, shown and openable. 92fe336 closed only
the lowercase spellings.

Two layers, each tested on its own:
  (a) the allow rule where a family is derived: the family part is lowercase
      ASCII letters a to z and nothing else, or there is no line;
  (b) the folder guard where a family shelf is opened and where a letter ref
      is resolved: real paths compared (samefile), never names as text; the
      folder must be exactly the one entry of that name in the letters folder,
      and never one of the reserved shelves reached through a family name.

Hermetic: the runway root and made-up letters in a temporary folder.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sovereign_stack import instants, witness
from sovereign_stack.witness import (
    LETTER_REFUSAL,
    _model_family,
    collect_lineage,
    collect_your_line,
    open_letter,
)
from tests import _phase4_fixture as fx
from tests import _runway_fixture as rf

HELD = datetime(2026, 12, 2, 15, 0, 0, tzinfo=timezone.utc)

OPUS_LETTER = rf.line_letter_name(3)  # addressed to the opus line only
OPUS_BODY = "Body of line letter 03."
SONNET_REF = "to_self/2026-12-20-to-another-line.md"
OTHER = rf.OTHER_LINE_WORD  # in the sonnet and fable letters only

# The spellings of LI1, each of which read the whole to_self shelf at 92fe336.
CASE_SPELLINGS = ["claude-Self-1", "claude-SELF-1", "claude-sElF", "claude-SeLf-1", "claude-ſelf-1"]

# The reviewer's other tries, each already closed at 92fe336: kept as
# regression tests.
OTHER_TRIES = [
    "self-1",
    "arrival",
    "SELF-1",
    "Self",
    "received-1",
    "threads-1",
    "breakthroughs-1",
    "claude-received-1",
    "claude-threads-1",
    "claude-breakthroughs-1",
    "claude-ARRIVAL-1",
    "claude-Opus-5",
    "claude-self%2F..%2Fto_self",
    "claude-%2E%2E",
    "claude-self\\..\\to_self",
    "claude-self/",
    "claude-/tmp",
    "/tmp/x",
    "claude-..",
    "claude-.self",
    "-self",
    "--self",
    ".self",
    "claude--self",
    "claude-",
    "claude",
    "-",
    "claude-self\x00x",
    "claude-ｓｅｌｆ",  # fullwidth "self"
    "claude-self​",  # zero-width space
    "claude-sélf",  # combining acute
    "grok-../to_self",
    "grok/../to_self",
    "house/",
    "house\\x",
    "claude-" + "a" * 300,
    "a" * 300,
    "claude-self-1",
    "claude-self/../to_self",
]

DOORS = {
    "where_did_i_leave_off": {"consume": False},
    "arrive": {},
    "arrive_lineage": {},
}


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
    rf.build_runway_root(tmp_path)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    return tmp_path


def _letters(root: Path) -> Path:
    return root / "comms" / "letters"


def _case_insensitive(root: Path) -> bool:
    return (_letters(root) / "TO_SELF").exists()


def test_the_temporary_folder_does_not_tell_case_apart(root):
    """How this suite confirms its ground: on this machine the temporary
    folder is on a volume that does not tell case apart, so to_Self opens the
    to_self shelf. Skipped where the disk tells case apart (layer (b) is then
    tested by symlinks below)."""
    if not _case_insensitive(root):
        pytest.skip("this temporary folder tells case apart")
    assert (_letters(root) / "to_Self").is_dir()
    assert os.path.samefile(_letters(root) / "to_Self", _letters(root) / "to_self")


def _sees_another_line(text: str) -> bool:
    return OTHER in text or OPUS_BODY in text or "Line letter 0" in text


# ── RED AT 92fe336: the case spellings, on every door and through open ─────


@pytest.mark.parametrize("door", sorted(DOORS))
@pytest.mark.parametrize("reader", CASE_SPELLINGS)
def test_a_case_spelling_sees_no_other_line_at_any_door(root, door, reader):
    text = fx.run_door(root, door, {**DOORS[door], "source_instance": reader, "full_content": True})
    assert not _sees_another_line(text), (door, reader)
    assert "Read as the line claude-" not in text


@pytest.mark.parametrize("reader", CASE_SPELLINGS)
@pytest.mark.parametrize("shelf", ["to_Self", "to_SELF", "to_self", "to_ſelf", "to_sElF"])
def test_a_case_spelling_opens_no_other_lines_letter(root, reader, shelf):
    assert open_letter(root, reader, f"{shelf}/{OPUS_LETTER}") is None
    assert open_letter(root, reader, SONNET_REF) is None
    text = fx.run_door(
        root,
        "arrive_lineage",
        {"source_instance": reader, "open": "letter", "ref": f"{shelf}/{OPUS_LETTER}"},
    )
    assert LETTER_REFUSAL in text
    assert OPUS_BODY not in text


@pytest.mark.parametrize("reader", CASE_SPELLINGS)
def test_layer_a_a_case_spelling_has_no_line(reader):
    assert _model_family(reader) is None
    assert witness.resolve_line(reader) == (None, witness.LINE_NONE)


def test_a_shelf_differing_only_by_case_is_refused_even_to_its_own_line(root):
    """The opus reader may open its own letter by its true ref, never by a ref
    whose shelf differs from it only by case."""
    assert open_letter(root, "claude-opus-5", f"to_self/{OPUS_LETTER}") is not None
    for shelf in ("to_Self", "to_SELF", "TO_SELF"):
        assert open_letter(root, "claude-opus-5", f"{shelf}/{OPUS_LETTER}") is None


# ── Layer (b) on its own, with layer (a) bypassed ───────────────────────────


@pytest.mark.parametrize("subdir", ["to_Self", "to_SELF", "TO_SELF", "to_ARRIVAL", "to_ſelf"])
def test_layer_b_a_family_folder_by_another_case_is_never_opened(root, subdir):
    items, total, _un, dirs = witness._gather_bucket(_letters(root), subdir)
    assert (items, total, dirs) == ([], 0, ())


def test_layer_b_letter_file_safety_compares_real_folders(root):
    base = _letters(root)
    meta = {"_name": OPUS_LETTER, "_shelf": "to_Self", "_path": str(base / "to_Self" / OPUS_LETTER)}
    assert not witness.letter_file_is_safe(meta, base)
    meta_ok = {
        "_name": OPUS_LETTER,
        "_shelf": "to_self",
        "_path": str(base / "to_self" / OPUS_LETTER),
    }
    assert witness.letter_file_is_safe(meta_ok, base)


@pytest.mark.parametrize(
    "target", ["to_self", "to_arrival", "breakthroughs", "received", "threads"]
)
def test_layer_b_a_family_folder_linked_to_a_reserved_shelf_is_never_read(root, target):
    base = _letters(root)
    (base / target).mkdir(exist_ok=True)
    rf._letter(
        base / target / "2026-02-02-reserved-marker.md",
        to="claude-sonnet",
        frm="fixture",
        written="2026-02-02",
        title=f"{OTHER} reserved marker",
        body=f"{OTHER} reserved body.",
    )
    os.symlink(base / target, base / "to_grok")
    data = collect_lineage(root, "grok-4.5", 100)
    assert data["family_dirs"] == ()
    assert not any(OTHER in (m.get("title") or "") for m in data["to_family"])
    yl = collect_your_line(root, "grok-4.5")
    assert not any(m.get("_shelf") == "to_grok" for m in yl["line"])
    assert open_letter(root, "grok-4.5", "to_grok/2026-02-02-reserved-marker.md") is None


def test_layer_b_a_family_folder_linked_out_of_the_letters_folder_is_never_read(
    root, tmp_path_factory
):
    outside = tmp_path_factory.mktemp("outside")
    rf._letter(
        outside / "2026-02-03-outside.md",
        to="grok",
        frm="fixture",
        written="2026-02-03",
        title="OUTSIDEMARK",
        body="OUTSIDEMARK body.",
    )
    os.symlink(outside, _letters(root) / "to_grok")
    data = collect_lineage(root, "grok-4.5", 100)
    assert data["family_dirs"] == ()
    assert open_letter(root, "grok-4.5", "to_grok/2026-02-03-outside.md") is None


def test_layer_b_a_plain_family_folder_still_opens(root):
    rf._letter(
        _letters(root) / "to_grok" / "2026-02-04-grok.md",
        to="grok",
        frm="fixture",
        written="2026-02-04",
        title="GROKMARK",
        body="GROKMARK body.",
    )
    data = collect_lineage(root, "grok-4.5", 100)
    assert data["family_dirs"] == ("to_grok",)
    assert open_letter(root, "grok-4.5", "to_grok/2026-02-04-grok.md") is not None


# ── The reviewer's other tries, kept as regressions ─────────────────────────


@pytest.mark.parametrize("reader", OTHER_TRIES)
def test_other_tries_see_and_open_no_other_line(root, reader):
    data = collect_lineage(root, reader, 100)
    shown = [m.get("title") or "" for b in ("to_self", "to_family") for m in data[b]]
    assert not any(OTHER in t or t.startswith("Line letter") for t in shown), reader
    yl = collect_your_line(root, reader)
    assert not any(
        OTHER in (m.get("title") or "") or (m.get("title") or "").startswith("Line letter")
        for m in yl["line"]
    ), reader
    for shelf in ("to_self", "to_Self", "to_SELF"):
        assert open_letter(root, reader, f"{shelf}/{OPUS_LETTER}") is None, (reader, shelf)


def test_the_one_inheritance_still_reads_as_ruled(root):
    to_self = _letters(root) / "to_self"
    rf._letter(
        to_self / "2026-03-03-f.md",
        to="claude-fable",
        frm="x",
        written="2026-03-03",
        title="FABLEMARK",
        body="b",
    )
    titles = {m.get("title") for m in collect_lineage(root, "claude-mythos-5", 100)["to_self"]}
    assert "FABLEMARK" in titles
    assert not any(t.startswith("Line letter") for t in titles)
