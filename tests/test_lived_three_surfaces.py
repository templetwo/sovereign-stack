"""A person's lived entries at three more surfaces (lived.py, the one rule).

A lived entry is never printed at a door: it appears there by its date and
label only, with the call that reads it (lived.shows_as_lived / door_row /
thread_door_row). Three surfaces had never been checked:

  (a) the answer of spiral_inherit;
  (b) the newest close The Descent prints at the full door;
  (c) the scribe's block at the doors: its greeting is model output written
      from build_scribe_chronicle_context, which carried full content.

Each test plants a made-up lived entry on a temporary root and shows its
words do not reach the surface, with a non-lived control whose words do.
A read by request (recall_insights, descend with a filter) still returns the
entry whole; one test pins that for The Descent.
"""

from __future__ import annotations

import json
from pathlib import Path

from sovereign_stack import lived as lived_mod
from sovereign_stack.memory import ExperientialMemory
from tests._phase4_fixture import run_door

LIVED_WORDS = "zephyrine marmalade orchard made-up words"
LIVED_HYP_WORDS = "quillwort lantern made-up hypothesis words"
LIVED_THREAD_WORDS = "brambleton kettle made-up thread words"
PLAIN_WORDS = "ordinary made-up control words"


def _root(tmp_path: Path) -> tuple[Path, ExperientialMemory]:
    root = tmp_path / ".sovereign"
    (root / "chronicle" / "insights").mkdir(parents=True)
    (root / "chronicle" / "protected.jsonl").write_text("")
    return root, ExperientialMemory(root=str(root / "chronicle"))


# ── (a) spiral_inherit ───────────────────────────────────────────────────────


def test_spiral_inherit_prints_lived_entries_by_date_and_label_only(tmp_path):
    root, mem = _root(tmp_path)
    mem.record_insight(
        domain="lived,fixture-day", content=LIVED_WORDS, intensity=0.9, layer="ground_truth"
    )
    mem.record_insight(
        domain="fixture-hyp",
        content=LIVED_HYP_WORDS,
        intensity=0.6,
        layer="hypothesis",
        observed_emotion=["calm"],
    )
    mem.record_insight(
        domain="fixture-plain", content=PLAIN_WORDS, intensity=0.6, layer="ground_truth"
    )
    mem.record_open_thread(question=LIVED_THREAD_WORDS, domain="lived,fixture-thread")

    for full in (False, True):
        out = run_door(root, "spiral_inherit", {"full_content": full})
        assert LIVED_WORDS not in out
        assert LIVED_HYP_WORDS not in out
        assert LIVED_THREAD_WORDS not in out
        assert PLAIN_WORDS in out  # control: the surface does print entries
        assert "lived entry · label: lived,fixture-day" in out
        assert "lived entry · label: fixture-hyp" in out
        assert "lived entry · label: lived,fixture-thread" in out


# ── (b) The Descent's newest close ───────────────────────────────────────────


def _plant_close(root: Path, *, lived_close: bool, lived_surprise: bool) -> None:
    ins = root / "chronicle" / "insights"
    (ins / "reflection").mkdir(parents=True, exist_ok=True)
    (ins / "surprise").mkdir(parents=True, exist_ok=True)
    close = {
        "timestamp": "2026-11-20T15:00:00+00:00",
        "domain": "reflection",
        "content": LIVED_WORDS,
        "intensity": 0.7,
        "layer": "hypothesis",
        "session_id": "fixture-session",
        "thread": "fixture",
        "source_instance": "made-up-seat",
        "close_session": True,
    }
    if lived_close:
        close["observed_emotion"] = ["tender"]
    surprise = {
        "timestamp": "2026-11-20T15:00:01+00:00",
        "domain": "surprise",
        "content": LIVED_HYP_WORDS,
        "intensity": 0.8,
        "layer": "hypothesis",
        "session_id": "fixture-session",
        "thread": "fixture",
        "source_instance": "made-up-seat",
    }
    if lived_surprise:
        surprise["vantage"] = sorted(lived_mod.LIVED_VANTAGES)[0]
    (ins / "reflection" / "f.jsonl").write_text(json.dumps(close) + "\n")
    (ins / "surprise" / "f.jsonl").write_text(json.dumps(surprise) + "\n")


def _descent_block(root: Path) -> str:
    from sovereign_stack import descent

    state = descent.gather_descent(root, depth="full")
    return "\n".join(descent.render_descent(state, generated_at="2026-11-21T00:00:00+00:00"))


def test_descent_newest_close_that_is_lived_prints_its_door_row(tmp_path):
    root, _ = _root(tmp_path)
    _plant_close(root, lived_close=True, lived_surprise=False)
    block = _descent_block(root)
    assert LIVED_WORDS not in block and LIVED_HYP_WORDS not in block
    assert "a lived entry, so its three parts are not printed here" in block
    assert "lived entry · label: reflection" in block


def test_descent_newest_close_with_a_lived_surprise_prints_its_door_row(tmp_path):
    root, _ = _root(tmp_path)
    _plant_close(root, lived_close=False, lived_surprise=True)
    block = _descent_block(root)
    assert LIVED_WORDS not in block and LIVED_HYP_WORDS not in block
    assert "lived entry · label: surprise" in block


def test_descent_control_and_read_by_request(tmp_path):
    from sovereign_stack import descent

    root, _ = _root(tmp_path)
    _plant_close(root, lived_close=False, lived_surprise=False)
    block = _descent_block(root)
    assert LIVED_WORDS in block  # control: an ordinary close is printed
    # A read BY REQUEST still returns a lived close whole.
    root2 = tmp_path / "second"
    (root2 / "chronicle" / "insights").mkdir(parents=True)
    (root2 / "chronicle" / "protected.jsonl").write_text("")
    _plant_close(root2, lived_close=True, lived_surprise=False)
    descend_text = descent.descend(sovereign_root=root2, month="2026-11")
    assert LIVED_WORDS in descend_text


# ── (c) the scribe's block ───────────────────────────────────────────────────


class _Turn:
    def __init__(self, role, message):
        self.role, self.message = role, message


class _FakeSession:
    """Duck-types what format_scribe_block reads. The greeting ECHOES the
    whole context it was given: the worst a model could do with it."""

    session_id = "fixture-scribe-session"

    def __init__(self, greeting):
        self.turns = [_Turn("assistant", greeting)]

    def handle_payload(self):
        return {"session_id": self.session_id}


def _scribe_context(root: Path, monkeypatch) -> str:
    from sovereign_stack import reflections as reflections_mod
    from sovereign_stack.scribe import context_builder as cb

    # Every store the builder can reach is the temporary root.
    monkeypatch.setattr(reflections_mod, "REFLECTIONS_DIR", root / "reflections")
    monkeypatch.setattr(cb, "SOVEREIGN_ROOT", root)
    monkeypatch.setattr(cb, "CHRONICLE_ROOT", root / "chronicle")
    monkeypatch.setattr(cb, "STACK_MAP_PATH", root / "stack_map" / "primary_routes.md")
    return cb.build_scribe_chronicle_context(
        chronicle_root=root / "chronicle", sovereign_root=root, include_route_map=False
    )


def test_scribe_context_and_block_carry_no_lived_words(tmp_path, monkeypatch):
    from sovereign_stack.scribe.bridge_integration import format_scribe_block

    root, mem = _root(tmp_path)
    mem.record_insight(
        domain="lived,fixture-day", content=LIVED_WORDS, intensity=0.9, layer="ground_truth"
    )
    mem.record_open_thread(question=LIVED_THREAD_WORDS, domain="lived,fixture-thread")
    mem.record_insight(
        domain="fixture-plain", content=PLAIN_WORDS, intensity=0.9, layer="ground_truth"
    )
    ctx = _scribe_context(root, monkeypatch)
    assert PLAIN_WORDS in ctx  # control: the context carries full content
    assert LIVED_WORDS not in ctx
    assert LIVED_THREAD_WORDS not in ctx
    assert "lived entry · label: lived,fixture-day" in ctx
    assert "lived entry · label: lived,fixture-thread" in ctx

    block = format_scribe_block(_FakeSession(greeting=ctx))
    assert LIVED_WORDS not in block and LIVED_THREAD_WORDS not in block
    assert PLAIN_WORDS in block
