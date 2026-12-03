#!/usr/bin/env python3
"""
Retire, once, the handoffs whose recorded reader names nobody.

WHY. Before the signature ledger (2026-08-31) a boot read stamped
`consumed_by` on every handoff it showed, and a caller that did not name
itself stamped a placeholder ("unknown", "test", ...). Those handoffs carry
no reader anyone can act on, and since the ledger they sit in EVERY reader's
queue: `HandoffEngine.unsigned_by` hides a handoff only when it is retired,
signed by that reader, or legacy-consumed by that same reader, and no real
reader is called "unknown". This Stack's first owner ruled on 2026-10-22
that they are retired (plan 2, decision 5). This script carries that ruling
out once.

WHAT IT DOES, AND WHAT IT NEVER DOES.
  * It finds every handoff whose `consumed_by` is one of the placeholders the
    store itself already refuses (`handoff.NON_IDENTIFYING_CONSUMERS`,
    compared the way the store compares: stripped, case-folded).
  * It finds, the same way, every handoff stamped consumed (`consumed_at` set)
    whose `consumed_by` is an empty or blank string: the store refuses that
    name too (`handoff._validate_reader_identity`), and such a handoff sits in
    every reader's queue just the same. Counted under the label "(empty)".
    Added 2026-12-02; a store where the earlier run already
    happened has its placeholder handoffs retired, so a run now retires only
    these. A handoff whose `consumed_by` is None was never read and is never
    counted.
  * It retires each one through the store's own `HandoffEngine.retire`, the
    one existing way to retire a handoff. That call appends one row per
    handoff to `retirements.jsonl` beside the store; the handoff files are
    never opened for writing, moved or deleted, so the retirement is
    reversible by removing those rows.
  * A handoff already retired is skipped, so a second run retires none.
  * It prints COUNTS ONLY: how many handoffs, how many per placeholder name,
    how many are already retired, how many it would retire (or did), and how
    many remain. It never prints a word of a handoff: no note, no author, no
    thread, no file name.

DRY RUN BY DEFAULT. Without `--apply` nothing is written and the store is not
even created if it is missing. `--apply` needs `--by NAME`: the name of whoever
ordered the run, recorded on every retirement row as `retired_by` (the store
refuses a placeholder there too).

THE ROOT is taken the way the code takes it (`provenance.default_sovereign_root`):
SOVEREIGN_ROOT if set, else ~/.sovereign. There is deliberately no flag to
point it elsewhere.

    python scripts/retire_placeholder_handoffs.py                      # dry run
    python scripts/retire_placeholder_handoffs.py --apply --by <name>  # act
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from sovereign_stack.handoff import NON_IDENTIFYING_CONSUMERS, HandoffEngine
from sovereign_stack.provenance import default_sovereign_root

REASON_TEMPLATE = (
    "consumed_by was the placeholder {name!r}, which names no reader; retired "
    "once under the ruling of 2026-10-22 by this Stack's first owner (plan 2, "
    "decision 5), by scripts/retire_placeholder_handoffs.py"
)

# The label an empty or blank `consumed_by` is counted under. Parenthesised so
# it can never be mistaken for a reader's name (no placeholder is spelled so).
EMPTY_LABEL = "(empty)"

EMPTY_REASON = (
    "consumed_by was an empty string, which names no reader; retired under the "
    "ruling of 2026-10-22 by this Stack's first owner (plan 2, decision 5), by "
    "scripts/retire_placeholder_handoffs.py"
)


def _placeholder_of(record: dict) -> str | None:
    """The placeholder this handoff's reader carries, case-folded, EMPTY_LABEL
    for an empty or blank reader on a handoff stamped consumed, or None."""
    reader = record.get("consumed_by")
    if not isinstance(reader, str):
        return None  # None: never read, never counted
    folded = reader.strip().lower()
    if not folded:
        return EMPTY_LABEL if record.get("consumed_at") else None
    return folded if folded in NON_IDENTIFYING_CONSUMERS else None


def _reason(name: str) -> str:
    return EMPTY_REASON if name == EMPTY_LABEL else REASON_TEMPLATE.format(name=name)


def survey(engine: HandoffEngine) -> dict:
    """Counts, and the handoff ids still to retire. Reads only."""
    records = engine._load_all()
    retired = engine.retired_ids()
    per_name: Counter[str] = Counter()
    already: Counter[str] = Counter()
    todo: list[tuple[str, str]] = []
    for rec in records:
        name = _placeholder_of(rec)
        if name is None:
            continue
        per_name[name] += 1
        hid = Path(rec.get("_path", "")).name
        if hid in retired:
            already[name] += 1
        else:
            todo.append((rec["_path"], name))
    return {
        "handoffs": len(records),
        "per_name": per_name,
        "already": already,
        "todo": todo,
    }


def _print_counts(s: dict, out) -> None:
    print(f"handoffs in the store: {s['handoffs']}", file=out)
    total = sum(s["per_name"].values())
    print(f"whose reader is a placeholder: {total}", file=out)
    for name in sorted(s["per_name"]):
        print(
            f"  {name}: {s['per_name'][name]} ({s['already'][name]} already retired)",
            file=out,
        )


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--apply", action="store_true", help="retire them (default: dry run)")
    parser.add_argument("--by", default=None, help="who ordered the run (required with --apply)")
    args = parser.parse_args(argv)

    root = default_sovereign_root()
    store = Path(root) / "handoffs"
    print(f"root: {root}", file=out)
    if not store.is_dir():
        # Said, not created: HandoffEngine() would mkdir it, and a dry run
        # changes nothing.
        print("no handoff store under this root; nothing to do", file=out)
        return 0
    if args.apply:
        # The store's own rule for a name (the one retire() applies to
        # retired_by on every row), checked before anything is written.
        by = (args.by or "").strip()
        if not by or by.lower() in NON_IDENTIFYING_CONSUMERS:
            print(
                "--apply needs --by NAME, naming who ordered this run (a placeholder "
                "such as 'unknown' is refused); nothing was retired",
                file=out,
            )
            return 2

    engine = HandoffEngine(root=str(root))
    before = survey(engine)
    _print_counts(before, out)

    if not args.apply:
        print(f"would retire: {len(before['todo'])}", file=out)
        print("dry run: nothing was written (pass --apply --by NAME to act)", file=out)
        return 0

    retired = 0
    for path, name in before["todo"]:
        # The existing call, and only it. It refuses a placeholder `retired_by`
        # (ValueError) before anything is written; that ends the run loudly.
        engine.retire(path, retired_by=by, reason=_reason(name))
        retired += 1

    after = survey(engine)
    print(f"retired now: {retired}", file=out)
    _print_counts(after, out)
    print(f"remaining with a placeholder reader and not retired: {len(after['todo'])}", file=out)
    return 0 if not after["todo"] else 1


if __name__ == "__main__":
    sys.exit(main())
