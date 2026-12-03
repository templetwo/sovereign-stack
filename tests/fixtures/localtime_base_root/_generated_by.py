"""How the files beside this one were made (kept for a reviewer; not a test).

The folder ``sovereign`` here is a made-up Stack root WRITTEN BY THE BASE
CODE of the local-time build (commit c955054, before any stamp changed), so
that tests/test_localtime_stamps.py can check that the new writers and
readers leave every byte of an older root as it was, apart from rows they
append. Every entry is made up. It was run once, like this, from a worktree
whose src/ was still at c955054:

    HOME=<fresh temp> SOVEREIGN_ROOT=<fresh temp> \\
    PYTHONPATH=src:clients python tests/fixtures/localtime_base_root/_generated_by.py <out>

and <out>/sovereign was copied here. Re-running it at a later commit writes
that commit's stamps, which is the point of keeping the output instead.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main(out: str) -> None:
    from sovereign_stack.handoff import HandoffEngine
    from sovereign_stack.memory import ExperientialMemory
    from sovereign_stack.policies import PolicyRegistry

    root = Path(out) / "sovereign"
    mem = ExperientialMemory(root=str(root / "chronicle"))
    mem.record_insight(
        domain="made-up,garden",
        content="The made-up tomato row was watered at dusk.",
        session_id="session_fixture_a",
        source_instance="fixture-writer",
    )
    mem.record_insight(
        domain="made-up,garden",
        content="The made-up bean row needs a taller frame.",
        session_id="session_fixture_a",
        layer="ground_truth",
        source_instance="fixture-writer",
    )
    mem.record_insight(
        domain="made-up,workshop",
        content="A made-up note about sharpening a chisel.",
        session_id="session_fixture_b",
        source_instance="fixture-writer",
    )
    mem.record_open_thread(
        question="Which made-up bed gets the afternoon shade?",
        context="made-up context",
        domain="made-up-garden",
        session_id="session_fixture_a",
        source_instance="fixture-writer",
    )
    tid = mem.get_open_threads(limit=5)[0]["thread_id"]
    mem.touch_thread(tid, "made-up touch", instance_id="fixture-writer")
    mem.record_learning(
        what_happened="A made-up hose was left running.",
        what_learned="Close the made-up valve first.",
        applies_to="made-up-garden",
        session_id="session_fixture_a",
        source_instance="fixture-writer",
    )
    hand = HandoffEngine(str(root))
    rec = hand.write(
        note="A made-up handoff for the next made-up seat.",
        source_instance="fixture-writer",
        source_session_id="session_fixture_a",
        thread="made-up",
    )
    hand.sign(rec["_path"], "fixture-reader")
    PolicyRegistry(root / "policies" / "policies.jsonl").set_policy(
        statement="A made-up policy: water before noon.",
        domain="made-up,garden",
        set_by="fixture-owner",
    )


if __name__ == "__main__":
    main(sys.argv[1])
