"""Shared, non-fixture support for both pytest suites.

Not a conftest and not a test module, deliberately: `watchman/tests/` has its
own `conftest.py`, so `from conftest import X` inside a test module resolves to
whichever conftest pytest imported most recently and dies at collection. A
plain module has one name and one meaning from anywhere on sys.path.

It holds the PINNED SEAT SURFACE and the measurement that checks it.

⚠ WHY A PINNED SURFACE EXISTS IN THE TEST LAYER AFTER THE PRODUCTION COPIES
WERE DELETED. `seat_identity` no longer remembers what the stack publishes — it
asks, once per cache window (HQ decision D2, 2026-09-06). That is right for the
bridge and useless for a test: the answer would then depend on which stack tree
happens to be importable on the machine running pytest, and on this machine
that is the LIVE checkout, a tree with no `RETIRED_TOOLS` at all. A gate test
would be green here and red there, or green today and red after somebody merges
the stack — the exact failure `tests/test_heartbeat_signals.py`'s own docstring
warns about. So every MECHANICS test decides against the fixed surface below.

THE COPY IS NOT TRUSTED — IT IS CHECKED.
`tests/test_seat_identity.py::test_the_pinned_surface_is_the_stack_release`
derives the real published/retired sets from the stack release source and
asserts these are they, skipping loudly when that source is not on disk. A
drift here is therefore a RED TEST, never a quiet change of policy — which is
the whole difference between this copy and the two production constants it
replaced.

Source: the Stack source of this repository at the version-2 tool retirement
(2026-12-02, the owner's ruling R4 as changed by R31). `list_tools` is every
registered tool minus `RETIRED_TOOLS`: 101 registered, 61 retired, 40
published (the ten of the first step, then the three message-board tools of
the second). The pin before it was release 1.23.0 (main 278d42b, served
2026-10-23: 101 registered, 48 retired, 53 published); the thirteen names
between the two are the version-2 retirements. Before that, release/2026-09-06 (100
registered, 48 retired, 52 published); the one name between those is `descend`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import seat_identity

PINNED_PUBLISHED = frozenset(
    {
        "archive_exchange", "arrive", "arrive_lineage", "check_mistakes",
        "close_session", "compass_check", "connectivity_status",
        "context_retrieve", "current_policies", "descend", "get_open_threads",
        "handoff", "heartbeat", "inspect_claim", "my_toolkit", "nape_ack",
        "nape_summary", "prior_for_turn", "recall_insights", "record_catch",
        "record_insight", "record_learning", "record_open_thread",
        "reflexive_surface", "resolve_thread_by_id", "season_review",
        "self_model", "set_policy", "signal_ack", "signals_summary",
        "spiral_inherit", "spiral_reflect", "spiral_status", "start_here",
        "supersede_insight", "the_ground", "thread_get_touches", "thread_touch",
        "triage_threads", "where_did_i_leave_off",
    }
)

PINNED_RETIRED = frozenset(
    {
        "agent_reflect", "arrive_delta", "ask_scribe", "comms_acknowledge",
        "comms_channels", "comms_get_acks", "comms_recall",
        "comms_unread_bodies", "complete_experiment",
        "decline_protected_record", "derive", "end_session_review",
        "get_compaction_context", "get_compaction_stats", "get_growth_summary",
        "get_inheritable_context", "get_my_patterns", "get_pending_experiments",
        "get_unresolved_uncertainties", "govern", "guardian_alerts",
        "guardian_audit", "guardian_baseline", "guardian_mcp_audit",
        "guardian_quarantine", "guardian_report", "guardian_scan",
        "guardian_status", "handoff_acted_on", "handoff_acted_on_records",
        "handoff_archaeology", "link_threads", "list_exchanges",
        "list_protected_thresholds", "mark_uncertainty", "metabolize",
        "nape_honks", "nape_honks_with_history", "nape_observe",
        "open_protected_record", "post_fix_verify", "prior_alignment_summary",
        "propose_experiment", "recall_exchange", "recall_reflections",
        "record_breakthrough", "record_collaborative_insight",
        "record_prior_alignment", "reflection_ack", "resolve_thread",
        "resolve_uncertainty", "retire_hypothesis", "route", "scan_thresholds",
        "session_handoff", "stack_write_check", "store_compaction_summary",
        "synthesize_now", "watch_cancel", "watch_resample", "watch_status",
    }
)

# Tools sovereign-stack publishes AFTER the pin above was taken: a declared,
# dated exception set, kept OUT of PINNED_PUBLISHED on purpose. PINNED_SURFACE
# is what every seat MECHANICS test decides against, and
# `test_the_pinned_surface_is_the_stack_release` checks it against the release
# worktree, which does not carry a name published after it.
#
# EMPTY AT THIS PIN. The pin moved to sovereign-stack release 1.23.0
# (main 278d42b) on 2026-10-23 and `descend` joined PINNED_PUBLISHED. The set
# stays as the mechanism for the NEXT tool the stack publishes after this pin:
# when non-empty it is checked two ways in tests/test_session_scope_retirement.py
# (disjoint from both pins, and actually published by the live stack source on
# disk). While it is empty those two checks, and the seat-grant premise test in
# tests/test_seat_identity.py, SKIP rather than pass on an empty set.
#
# Past entry, kept as history:
#   descend — THE DESCENT, stack ff54484, live 2026-10-08 07:49 EDT; granted to
#             the `read` scope on Anthony's word 2026-10-10. Since-pin until
#             2026-10-23, when it joined PINNED_PUBLISHED with release 1.23.0.
PUBLISHED_SINCE_PIN = frozenset()

PINNED_SURFACE = seat_identity.Surface(
    PINNED_PUBLISHED,
    PINNED_RETIRED,
    "test pin: sovereign-stack version-2 tool retirement (2026-12-02)",
)

# The Stack source this bridge ships beside. Since the one-repository build
# (2026-12-01) that is the repository's own `src`, one folder above this file;
# before the join it was a release worktree, then the live checkout, both under
# the owner's home. Named as a tuple so a skip message can say where it looked.
REPO_SRC = Path(__file__).resolve().parent.parent / "src"
STACK_TREES = (REPO_SRC,)


def release_stack_surface(trees=STACK_TREES):
    """(published, retired, tree) measured from the stack source on disk.

    ⚠ IN A SUBPROCESS, AND THAT IS LOAD-BEARING. `bridge` inserts the
    repository's `src` at import (before the 2026-12-01 join: a home-folder
    checkout), so this test process ALREADY has `sovereign_stack` bound. Importing the release tree's
    server here would either silently reuse the live package — measuring the
    wrong tree while looking like it measured the right one — or half-import a
    second copy of a package that is already in sys.modules. A subprocess with
    its own PYTHONPATH cannot make that mistake, and it reports back the file
    it actually loaded so the caller can check rather than assume.

    Skips (loudly, naming the paths it tried) rather than failing when no stack
    source is on disk: a bridge checkout without its companion repo is a
    legitimate state, and turning that into a red suite teaches people to
    ignore a red suite.
    """
    tree = next(
        (p for p in trees if (p / "sovereign_stack" / "server.py").exists()), None
    )
    if tree is None:
        pytest.skip(
            "no sovereign-stack source on disk (looked in "
            + ", ".join(str(p) for p in trees)
            + "); the published surface cannot be measured, so this is SKIPPED "
            "rather than assumed"
        )
    code = (
        "import json, sovereign_stack, sovereign_stack.server as s\n"
        "retired = sorted(s.RETIRED_TOOLS)\n"
        "names = [t.name for t in s._registered_tools()]\n"
        "print(json.dumps({'loaded': sovereign_stack.__file__, 'retired': retired,\n"
        "  'published': sorted(n for n in names if n not in set(retired))}))"
    )
    env = dict(os.environ, PYTHONPATH=str(tree), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=180
    )
    if out.returncode != 0:
        pytest.skip(f"the stack source at {tree} did not import: {out.stderr[-400:]}")
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert str(tree) in data["loaded"], (
        "the subprocess measured a DIFFERENT stack tree than the one asked for: "
        f"{data['loaded']}"
    )
    return frozenset(data["published"]), frozenset(data["retired"]), tree


def stack_release_tree() -> Path | None:
    """The `src` of the Stack this bridge ships beside, or None.

    D3 and D8 need the Stack the bridge ships beside specifically. Before the
    one-repository build (2026-12-01) that was a release worktree under the
    owner's home; since the join it is this repository's own `src`, so the
    answer is STACK_TREES[0] whenever it carries signal_ledger.py.
    """
    tree = STACK_TREES[0]
    return tree if (tree / "sovereign_stack" / "signal_ledger.py").exists() else None
