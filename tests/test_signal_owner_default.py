"""A fresh Stack's signal rows name nobody, or whom its owner's settings name.

Version 2 (2026-12-02), one of the owner limits named
under "One repository" in the build plan: the signal ledger's default `owner`
(whose queue a new signal lands in) was one house's watch-seat name written in
code, so a fresh Stack's first heartbeat wrote rows naming a seat that Stack
never had. Now: owner.json `signal_owner` under the ledger's root, else the
word for nobody. Every name here is made up.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sovereign_stack import signal_ledger as sl

# The default this build removed, named only so the test can say it is gone.
OLD_DEFAULT = "watch-2/3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _owners(root) -> set:
    return {row.get("owner") for row in sl.load_latest(root).values()}


def _one_halt(root):
    (root / "daemons" / "halts").mkdir(parents=True, exist_ok=True)
    (root / "daemons" / "halts" / "20990101T000000.md").write_text("halt\n", encoding="utf-8")


def test_a_fresh_roots_first_signal_rows_name_nobody(tmp_sovereign_root):
    root = tmp_sovereign_root
    _one_halt(root)
    sl.scan_all(root)
    owners = _owners(root)
    assert owners, "the scan opened no signal; the test proves nothing"
    assert owners == {"unassigned"}
    assert OLD_DEFAULT not in owners


def test_open_signal_with_no_owner_names_nobody(tmp_sovereign_root):
    root = tmp_sovereign_root
    row = sl.open_signal(source="halt", native_id="made-up-1", produced_at=_now(), root=root)
    assert row["owner"] == "unassigned"


def test_the_owners_setting_names_the_queue(tmp_sovereign_root):
    root = tmp_sovereign_root
    (root / "owner.json").write_text(json.dumps({"signal_owner": "made-up-watch"}))
    _one_halt(root)
    sl.scan_all(root)
    assert _owners(root) == {"made-up-watch"}
    row = sl.open_signal(source="halt", native_id="made-up-2", produced_at=_now(), root=root)
    assert row["owner"] == "made-up-watch"


def test_an_unusable_setting_names_nobody(tmp_sovereign_root):
    root = tmp_sovereign_root
    (root / "owner.json").write_text(json.dumps({"signal_owner": "   "}))
    row = sl.open_signal(source="halt", native_id="made-up-3", produced_at=_now(), root=root)
    assert row["owner"] == "unassigned"


def test_a_caller_that_names_an_owner_is_unchanged(tmp_sovereign_root):
    root = tmp_sovereign_root
    (root / "owner.json").write_text(json.dumps({"signal_owner": "made-up-watch"}))
    row = sl.open_signal(
        source="halt", native_id="made-up-4", produced_at=_now(), owner="made-up-desk", root=root
    )
    assert row["owner"] == "made-up-desk"
