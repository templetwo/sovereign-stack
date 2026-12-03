"""Names, not paths: a refusal or a footer names a file by its name under the
Stack's root, never by an absolute path.

Version 2 build-out, 2026-12-02 (the protected list, piece P3). On the
starting commit 12919c8:
- `descend`'s refusal, with the protected list unreadable, read only
  "THE DESCENT: the close store could not be read (LedgerUnreadable)": it did
  not name the file;
- the lineage footer of the full door and the gentle door printed this
  machine's absolute path to the letters folder.
The third text named in the piece, the bridge seat guard's refusal, is tested
in the bridge suite (bridge/tests/test_seat_protected.py, "one reader").

Temporary roots and made-up records only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import _phase4_fixture as fx  # noqa: E402

from sovereign_stack import descent  # noqa: E402

FOOTER_NAME = "comms/letters/ under the Stack's root folder"


def _break_list(chron: Path, state: str) -> None:
    path = chron / "protected.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    if state == "damaged-line":
        path.write_text('{"action": "protect", "claim_id": "' + "d" * 64 + '"\n', encoding="utf-8")
    elif state == "directory":
        if path.exists():
            path.unlink()
        path.mkdir()
    elif state == "dangling-symlink":
        if path.exists():
            path.unlink()
        os.symlink(chron / "nowhere" / "protected.jsonl", path)
    else:  # pragma: no cover - the table below is the whole list
        raise AssertionError(state)


@pytest.mark.parametrize("state", ["damaged-line", "directory", "dangling-symlink"])
def test_descend_refusal_names_the_list_file_and_no_path(tmp_path: Path, state: str):
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    fx.plant_close_store(root)
    _break_list(root / "chronicle", state)
    for kw in ({}, {"month": "2026-07"}):
        with pytest.raises(ValueError) as info:
            descent.descend(sovereign_root=root, **kw)
        msg = str(info.value)
        assert msg.startswith("THE DESCENT: the close store could not be read (LedgerUnreadable: ")
        assert "protected.jsonl" in msg
        assert msg.endswith("; the file is under the chronicle folder)")
        assert str(tmp_path) not in msg
        assert "/" not in msg.split("(", 1)[1]  # no path of any kind in the detail


def test_descend_damaged_line_exact_text(tmp_path: Path):
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    fx.plant_close_store(root)
    _break_list(root / "chronicle", "damaged-line")
    with pytest.raises(ValueError) as info:
        descent.descend(sovereign_root=root)
    assert str(info.value) == (
        "THE DESCENT: the close store could not be read (LedgerUnreadable: line 1 of "
        "protected.jsonl does not parse; the file is under the chronicle folder)"
    )


@pytest.mark.parametrize("door", ["full", "gentle"])
def test_lineage_footer_names_the_letters_folder_not_a_path(tmp_path: Path, door: str):
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    text = fx.run_all_doors(root)[door]
    footer = [ln for ln in text.splitlines() if "inline the letter bodies" in ln]
    assert footer == [
        "  Pass full_content=true to inline the letter bodies (local seats can also read "
        + FOOTER_NAME
        + ")"
    ]
    assert str(root) not in text
    assert str(tmp_path) not in text


def test_lineage_footer_with_bodies_inlined_names_no_path(tmp_path: Path):
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    text = fx.run_door(
        root,
        "where_did_i_leave_off",
        {"consume": False, "source_instance": "phase4-reader", "full_content": True},
    )
    assert "  (Letter bodies inlined above. Source: " + FOOTER_NAME + ")" in text.splitlines()
    assert str(tmp_path) not in text
