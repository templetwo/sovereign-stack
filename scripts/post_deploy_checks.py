#!/usr/bin/env python3
"""
Three checks of the live record, run by hand by the owner's main seat after a
deploy. Read-only. PASS or FAIL per check, with counts and field names only.

WHY. Until 2026-12-02 nine tests made these checks against the owner's real
store from inside the test suite. Since that day no test may read the real
record (sovereign_stack.live_store_guard), so those tests skip everywhere, and
three of their checks have no made-up stand-in (found by a review of
2026-12-02). They belong after a deploy, run on purpose, not in a
suite. The three:

  1. census_matches_console: for each bridge queue the console can route
     (gate_census._DIR_TO_SOURCE), the census on the public heartbeat
     (gate_census.measure_gate) counts the same proposals, and the same
     pending ones, as the console's own list (bridge_core.cli._SubstrateOps),
     and the console reads the very folder the census found. The census is
     the module's stated trust anchor; this is the reason to believe it.
  2. no_seat_name_in_public_block: no seat name a proposal carries
     (its source_instance, every proposal on every routed queue), and none of
     the substrate seat spellings the old test named, appears anywhere in the
     census block, and no key in it is named content, domain or records.
  3. landed_distillate_reads_and_is_refused: the chronicle's distillates
     folder still reads whole (descent.load_distillates), and each distillate
     named with --expect-refused is on disk, still read, and still refused by
     the landing gate (descent.validate_sidecar_for_landing).

WHAT IT PRINTS. The root, then one line per check: PASS or FAIL, then counts,
the names of queues, fields and shape ids, and the type of any error. Never a
word of an entry, a proposal or a letter: no note, no content, no seat name,
no error message (only its type, or a shape id taken from it). A check it
cannot measure is a FAIL, never a PASS.

WHAT IT NEVER DOES. It writes nothing, starts nothing and opens no socket.
It calls only readers; the console's list call makes its queue folder if it
is missing, so the console is asked only about queues the census found on
disk. Warnings the readers log (which name a proposal's file) are silenced.

THE ROOT is taken the way the code takes it: SOVEREIGN_ROOT if set, else
~/.sovereign (provenance.default_sovereign_root). The bridge's heartbeat and
the grok queue read ~/.sovereign; with SOVEREIGN_ROOT pointing elsewhere,
check 1 says so by naming the two folders.

    python scripts/post_deploy_checks.py --expect-refused <distillate id>

Exit 0 when every check passes, 1 when any fails, 2 on a usage error.
Written for the version 2 build-out, 2026-12-02.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# The substrate seat spellings the census's old live test asserted absent
# (tests/test_gate_census.py, test_public_block_leaks_no_proposal_content).
KNOWN_SEAT_SPELLINGS = ("chatgpt-openai-bridge", "grok-xai", "grok-4.5", "grok-4.6")
FORBIDDEN_KEYS = ("content", "domain", "records")
# A shape id in a landing-gate refusal ("shape L10: month ..."): the only part
# of that message printed. Format from descent.py's shape ids.
_SHAPE_ID = re.compile(r"\bshape ([A-Z]{1,2}\d{1,3})\b")


class Report:
    def __init__(self, out) -> None:
        self.out = out
        self.results: list[tuple[str, bool]] = []

    def line(self, name: str, ok: bool, detail: str) -> None:
        self.results.append((name, ok))
        print(f"CHECK {name}: {'PASS' if ok else 'FAIL'} ({detail})", file=self.out)


def _keys_and_strings(value, path: tuple = ()):
    """Every (path, "key", key) and (path, "value", string) in a JSON-shaped
    value. A key's path is its PARENT's, so the key itself is never in it."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield path, "key", str(k)
            yield from _keys_and_strings(v, (*path, str(k)))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _keys_and_strings(v, (*path, f"[{i}]"))
    elif isinstance(value, str):
        yield path, "value", value


def _printable_path(path: tuple, names: list[str]) -> str:
    """The path as dotted text, cut before the first part that holds a name,
    so a seat name that became a key is never printed."""
    kept = []
    for part in path:
        if any(n and n in part for n in names):
            kept.append("<withheld>")
            break
        kept.append(part)
    return ".".join(kept) or "(top)"


def _console_rows(source: str):
    from bridge_core.cli import _SubstrateOps

    ops = _SubstrateOps(source)
    folder = Path(ops._pending_dir_at_use())
    return ops, folder


def check_census(root: Path, report: Report) -> tuple[dict | None, list[str]]:
    """Check 1. Returns the census (for check 2) and the seat names the
    proposals carry (never printed)."""
    from sovereign_stack import gate_census

    name = "census_matches_console"
    seats: list[str] = []
    try:
        census = gate_census.measure_gate(datetime.now(timezone.utc), root=root)
    except Exception as exc:  # noqa: BLE001 — any failure is a FAIL, named by type
        report.line(name, False, f"the census could not be measured: {type(exc).__name__}")
        return None, seats
    substrates = census.get("substrates") or {}
    parts, ok, measured = [], True, 0
    for dirname, source in sorted(gate_census._DIR_TO_SOURCE.items()):
        if dirname not in substrates:
            parts.append(f"{dirname}: no queue on disk")
            continue
        entry = substrates[dirname]
        if entry.get("status") != "measured":
            reason_type = str(entry.get("reason", "")).split(":", 1)[0] or "no reason"
            parts.append(f"{dirname}: census status {entry.get('status')} ({reason_type})")
            ok = False
            continue
        census_folder = (root / dirname / "pending_writes").resolve()
        try:
            ops, folder = _console_rows(source)
            if folder.resolve() != census_folder:
                parts.append(
                    f"{dirname}: the console reads {folder}, the census found {census_folder}"
                )
                ok = False
                continue
            rows = ops.list(None)
            pending = ops.list("pending")
        except Exception as exc:  # noqa: BLE001
            parts.append(f"{dirname}: the console could not list: {type(exc).__name__}")
            ok = False
            continue
        measured += 1
        seats.extend(
            r["source_instance"]
            for r in rows
            if isinstance(r.get("source_instance"), str) and r["source_instance"].strip()
        )
        c_total = entry.get("total_proposals")
        c_pending = (entry.get("by_status") or {}).get("pending", 0)
        same = c_total == len(rows) and c_pending == len(pending)
        ok = ok and same
        parts.append(
            f"{dirname}: census {c_total} proposals, {c_pending} pending; "
            f"console {len(rows)}, {len(pending)}{'' if same else ' (DIFFER)'}"
        )
    if measured == 0:
        ok = False
        parts.append("no routed queue was measured, so nothing was compared")
    report.line(name, ok, "; ".join(parts))
    return census, seats


def check_public_block(census: dict | None, seats: list[str], report: Report) -> None:
    """Check 2. Prints counts and key paths only, never a name."""
    name = "no_seat_name_in_public_block"
    if census is None:
        report.line(name, False, "no census to read (check 1 could not measure it)")
        return
    names = sorted({s for s in seats} | set(KNOWN_SEAT_SPELLINGS))
    hits: set[str] = set()
    bad_keys: set[str] = set()
    for path, kind, text in _keys_and_strings(census):
        where = _printable_path(path, names)
        if kind == "key" and text in FORBIDDEN_KEYS:
            bad_keys.add(where)
        if any(seat and seat in text for seat in names):
            hits.add(where + (" (a key)" if kind == "key" else ""))
    ok = not hits and not bad_keys
    detail = (
        f"seat names checked: {len(names)} ({len(set(seats))} from proposals, "
        f"{len(KNOWN_SEAT_SPELLINGS)} fixed); places holding one: {len(hits)}"
        + (f" at {', '.join(sorted(hits))}" if hits else "")
        + f"; keys named {'/'.join(FORBIDDEN_KEYS)}: {len(bad_keys)}"
        + (f" at {', '.join(sorted(bad_keys))}" if bad_keys else "")
    )
    report.line(name, ok, detail)


def check_distillate(root: Path, expect_refused: list[str], report: Report) -> None:
    """Check 3."""
    from sovereign_stack import descent

    name = "landed_distillate_reads_and_is_refused"
    chronicle = root / "chronicle"
    try:
        newest, _covered, on_disk, withdrawn = descent.load_distillates(chronicle)
    except Exception as exc:  # noqa: BLE001
        report.line(name, False, f"the distillates folder does not read: {type(exc).__name__}")
        return
    parts = [
        f"distillates on disk: {on_disk}, withdrawn: {withdrawn}, "
        f"newest in force: {'yes' if newest is not None else 'none'}"
    ]
    ok = newest is not None
    if not expect_refused:
        ok = False
        parts.append("no distillate named with --expect-refused, so the refusal was not checked")
    for i, did in enumerate(expect_refused, 1):
        label = f"expected-refused #{i}"
        path = chronicle / descent.INDEX_DIRNAME / f"{did}{descent.INDEX_SUFFIX}"
        try:
            doc = json.loads(path.read_bytes().decode("utf-8"))
        except FileNotFoundError:
            parts.append(f"{label}: not on disk")
            ok = False
            continue
        except Exception as exc:  # noqa: BLE001
            parts.append(f"{label}: does not read: {type(exc).__name__}")
            ok = False
            continue
        try:
            descent.validate_sidecar_for_landing(doc, did)
        except descent.DistillateIndexError as exc:
            m = _SHAPE_ID.search(str(exc))
            parts.append(f"{label}: refused for landing" + (f" (shape {m.group(1)})" if m else ""))
            continue
        except Exception as exc:  # noqa: BLE001
            parts.append(f"{label}: the landing gate raised {type(exc).__name__}")
            ok = False
            continue
        parts.append(f"{label}: PASSED the landing gate, expected a refusal")
        ok = False
    report.line(name, ok, "; ".join(parts))


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument(
        "--expect-refused",
        action="append",
        default=[],
        metavar="ID",
        help="a landed distillate id the landing gate must still refuse (repeatable)",
    )
    args = parser.parse_args(argv)

    from sovereign_stack.provenance import default_sovereign_root

    # The two connector packages import their OAuth modules, which make their
    # oauth folders and set folder modes when imported. Nothing this script
    # calls uses them (they register a token validator for the connector
    # doors), so an empty module stands in for each, and the script writes
    # nothing at all. Measured on a made-up root: without this, six folders
    # appeared under it (tests/test_post_deploy_checks.py hashes the tree).
    import types

    for name in ("grok_bridge.oauth", "openai_bridge.oauth"):
        sys.modules.setdefault(name, types.ModuleType(name))

    # The readers log a warning naming a proposal's FILE for an unreadable one;
    # this script prints no such name, so warnings are silenced for its run.
    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        root = Path(default_sovereign_root())
        print(f"root: {root}", file=out)
        report = Report(out)
        census, seats = check_census(root, report)
        check_public_block(census, seats, report)
        check_distillate(root, args.expect_refused, report)
    finally:
        logging.disable(previous)
    passed = sum(1 for _, ok in report.results if ok)
    total = len(report.results)
    print(f"RESULT: {'PASS' if passed == total else 'FAIL'} ({passed} of {total})", file=out)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
