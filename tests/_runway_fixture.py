"""
A made-up root for the runway tests (2026-12-01): the phase-4 fixture plus a
line of lineage letters for one reader, letters for another line, letters for
every arrival, and helpers to plant a heavy entry and a law.

Every byte is synthetic. No letter, entry or law here is copied from any real
store; names are fixture names.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests import _phase4_fixture as fx

READER = "claude-opus-5-5"
OTHER_LINE_WORD = "ZEPHYRINE"  # appears only in letters to another line
NEWEST_BODY = (
    "The newest line letter opens here.\n"
    "\n"
    "A second paragraph, kept whole, with a line break\n"
    "inside it and    spaces kept as written.\n"
    "\n"
    "The last paragraph of the newest line letter."
)


def _letter(path: Path, *, to: str | None, frm: str, written: str, title: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = ["---", f"from: {frm}"]
    if to is not None:
        fm.append(f"to: {to}")
    fm += [f"written_at: {written}", "---"]
    path.write_text("\n".join(fm) + f"\n# {title}\n\n{body}\n")


def line_letter_name(i: int) -> str:
    return f"2026-{i:02d}-05-line-letter-{i:02d}.md"


def build_runway_root(root: Path, *, n_line: int = 12, newest_body: str = NEWEST_BODY) -> None:
    fx.build_fixture(root)
    letters = root / "comms" / "letters"
    for i in range(1, n_line + 1):
        body = (
            newest_body if i == n_line else f"Body of line letter {i:02d}.\n\nIts second paragraph."
        )
        _letter(
            letters / "to_self" / line_letter_name(i),
            to="claude-opus" if i % 2 == 0 else "claude-opus-5",
            frm=f"fixture-opus-seat-{i:02d}",
            written=f"2026-{i:02d}-05",
            title=f"Line letter {i:02d}",
            body=body,
        )
    # Letters to OTHER lines, one of them newer than every line letter.
    _letter(
        letters / "to_self" / "2026-12-20-to-another-line.md",
        to="claude-sonnet",
        frm="fixture-sonnet-seat",
        written="2026-12-20",
        title=f"{OTHER_LINE_WORD} for the sonnet line",
        body=f"{OTHER_LINE_WORD} body words.",
    )
    _letter(
        letters / "to_self" / "2026-11-30-to-fable.md",
        to="claude-fable",
        frm="fixture-fable-seat",
        written="2026-11-30",
        title=f"{OTHER_LINE_WORD} for the fable line",
        body=f"{OTHER_LINE_WORD} fable body.",
    )
    # Letters for every arrival (the fixture already holds one to_arrival).
    for i in range(1, 3):
        _letter(
            letters / "to_arrival" / f"2026-0{i}-01-arrival-{i}.md",
            to=None,
            frm="fixture-house",
            written=f"2026-0{i}-01",
            title=f"Arrival letter {i}",
            body=f"Arrival body {i}.",
        )
    bt = letters / "breakthroughs" / "2026-03-03-a-breakthrough.md"
    bt.parent.mkdir(parents=True, exist_ok=True)
    bt.write_text(
        "---\nfrom: fixture-house\nevent_date: 2026-03-03\n---\n# A breakthrough\n\nIt held.\n"
    )


def plant_heavy_entry(
    root: Path,
    *,
    content: str,
    timestamp: str,
    domain: str,
    lived: bool,
    intensity: float = 0.95,
) -> None:
    """One entry at intensity >= 0.9, newer than the fixture's own marker."""
    rec = {
        "timestamp": timestamp,
        "domain": domain,
        "content": content,
        "intensity": intensity,
        "layer": "ground_truth",
        "session_id": "runwayfixture",
    }
    if lived:
        rec["lived"] = True
    path = root / "chronicle" / "insights" / domain / "runwayfixture.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(rec) + "\n")


def plant_law(root: Path, *, policy_id: str, statement: str, timestamp: str) -> None:
    path = root / "policies" / "policies.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "policy_id": policy_id,
        "version": 1,
        "timestamp": timestamp,
        "statement": statement,
        "domain": "fixture,law",
        "status": "active",
        "set_by": "fixture-owner",
        "by": "",
        "source_refs": [],
    }
    with open(path, "a") as f:
        f.write(json.dumps(rec) + "\n")


def door_sizes(root: Path) -> dict[str, int]:
    """Characters in each door's answer for READER on this root."""
    out = {}
    for name, args in (
        ("where_did_i_leave_off", {"consume": False, "source_instance": READER}),
        ("arrive", {"source_instance": READER}),
        ("arrive_lineage", {"source_instance": READER}),
    ):
        out[name] = len(fx.run_door(root, name, args))
    return out
