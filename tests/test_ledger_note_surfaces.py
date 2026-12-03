"""The replaced-by ledger's condition reaches the texts that print entries.

memory.supersession_ledger_note gives one plain line, or None, from the
derived key finalize_read puts on the entries in hand. Each text that prints
entries read through finalize_read appends it where the text is assembled:
the full door, the foyer, spiral_inherit, the_ground. inspect_claim carries a
field, season_review one digest line. With a clean ledger, or none on a store
that never superseded, every text is byte for byte as before: each test
renders it twice, once as built and once with the helper forced to None (the
path of 27c3b96), and requires equality. The line is checked against the
watcher's own error-word function. All roots are temporary; words made up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from sovereign_stack import memory as memory_mod
from sovereign_stack.memory import ExperientialMemory, supersession_ledger_note
from sovereign_stack.nape_daemon import _result_has_error_word
from sovereign_stack.provenance import derive_claim_id
from tests._phase4_fixture import run_door

NOTE_HEAD = "Note: the replaced-by ledger (supersessions.jsonl)"


def _marker(state, lines=None):
    m = {"_supersession_ledger_state": state}
    if state == "damaged":
        m["_supersession_ledger_unreadable_lines"] = lines
    return m


# ── the line itself ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "marker", [_marker("damaged", 1), _marker("damaged", 7), _marker("damaged"), _marker("missing")]
)
def test_the_line_is_not_scored_by_the_watcher(marker):
    line = supersession_ledger_note([marker])
    assert line and line.startswith(NOTE_HEAD)
    assert "may have been replaced" in line
    assert _result_has_error_word(line) is False
    # Positive control: the watcher does score a real error word.
    assert _result_has_error_word(line + " failed") is True


def test_the_line_gives_the_count_and_is_absent_otherwise():
    assert "has 3 unreadable lines" in supersession_ledger_note([_marker("damaged", 3)])
    assert "has 1 unreadable line," in supersession_ledger_note([_marker("damaged", 1)])
    assert "could not be opened" in supersession_ledger_note([_marker("damaged")])
    assert supersession_ledger_note([{"content": "x"}], None, []) is None
    assert supersession_ledger_note() is None


# ── a store with a supersession, then the ledger damaged / gone / clean ─────


def _store(tmp_path: Path, ground: bool = True) -> tuple[Path, ExperientialMemory]:
    root = tmp_path / ".sovereign"
    (root / "chronicle" / "insights").mkdir(parents=True)
    (root / "chronicle" / "protected.jsonl").write_text("")
    mem = ExperientialMemory(root=str(root / "chronicle"))
    old = mem.record_insight(
        domain="fixture-gt", content="an old made-up fact", intensity=0.95, layer="ground_truth"
    )
    old_row = json.loads(Path(old).read_text().splitlines()[-1])
    mem.record_insight(
        domain="fixture-gt",
        content="a newer made-up fact",
        intensity=0.95,
        layer="ground_truth",
        supersedes=[derive_claim_id(old_row)],
        carry_forward_summary="carries the made-up fact forward",
    )
    if ground:
        mem.record_insight(
            domain="the-ground,catch,fixture",
            content="a made-up catch",
            intensity=0.6,
            layer="ground_truth",
        )
    return root, mem


def _damage(root: Path) -> None:
    with open(root / "chronicle" / "supersessions.jsonl", "a") as f:
        f.write("{torn\n")


def _remove(root: Path) -> None:
    (root / "chronicle" / "supersessions.jsonl").unlink()


def _texts(root: Path) -> dict[str, str]:
    from sovereign_stack.ground import the_ground

    return {
        "full": run_door(root, "where_did_i_leave_off", {"source_instance": "fixture-seat"}),
        "foyer": run_door(root, "arrive", {"source_instance": "fixture-seat"}),
        "spiral_inherit": run_door(root, "spiral_inherit", {}),
        "the_ground": the_ground(chronicle_root=root / "chronicle"),
    }


def _without_helper(monkeypatch, root: Path) -> dict[str, str]:
    """The same texts on 27c3b96's path: the helper never yields a line."""
    from sovereign_stack import arrival_state, server

    with monkeypatch.context() as m:
        for mod in (arrival_state, server, memory_mod):
            m.setattr(mod, "supersession_ledger_note", lambda *a, **k: None)
        return _texts(root)


# spiral_inherit opens a NEW spiral on every call and prints its id, which is
# the clock to the second ("New session: spiral_20261202_173219"). The shared
# normalize masks the "  Session: " lines of the other doors and not this one,
# so the two builds this file compares differed whenever a second turned
# between them: the never-superseded case failed about 3 runs in 20 (measured
# 2026-12-02). The id is the code's, minted fresh by design; the test masks it.
_FRESH_SPIRAL_ID = re.compile(r"(New session: )spiral_\d{8}_\d{6}")


def _normalize(text: str) -> str:
    # Door texts carry the clock and a fresh spiral id; neither is ours.
    from tests._phase4_fixture import normalize

    return _FRESH_SPIRAL_ID.sub(r"\1<SID>", normalize(text))


def test_a_fresh_spiral_id_is_not_a_difference():
    """The cause of the flaky never-superseded case, pinned: two builds a
    second apart must normalise to the same text."""
    a = "New session: spiral_20261202_173219\nPhase: Initialization\n"
    b = "New session: spiral_20261202_173220\nPhase: Initialization\n"
    assert _normalize(a) == _normalize(b)
    assert "spiral_2026" not in _normalize(a)


@pytest.mark.parametrize("state", ["clean", "never-superseded"])
def test_texts_are_byte_for_byte_as_before_without_a_condition(tmp_path, monkeypatch, state):
    if state == "clean":
        root, _ = _store(tmp_path)
    else:
        root = tmp_path / ".sovereign"
        (root / "chronicle" / "insights").mkdir(parents=True)
        (root / "chronicle" / "protected.jsonl").write_text("")
        mem = ExperientialMemory(root=str(root / "chronicle"))
        mem.record_insight(
            domain="fixture-gt", content="a made-up fact", intensity=0.95, layer="ground_truth"
        )
        mem.record_insight(
            domain="the-ground,catch,fixture",
            content="a made-up catch",
            intensity=0.6,
            layer="ground_truth",
        )
    built = _texts(root)
    old = _without_helper(monkeypatch, root)
    for name in built:
        assert NOTE_HEAD not in built[name], name
        assert _normalize(built[name]) == _normalize(old[name]), name


@pytest.mark.parametrize("break_it", [_damage, _remove])
def test_the_line_reaches_each_text_when_the_ledger_is_damaged_or_missing(tmp_path, break_it):
    root, _ = _store(tmp_path)
    break_it(root)
    texts = _texts(root)
    if break_it is _remove:
        # The named limit of the "missing" sign: it sees only the entries in
        # hand. the_ground's catches carry no `supersedes` breadcrumb, so a
        # gone ledger is silent there (damaged is not: that is read).
        assert NOTE_HEAD not in texts.pop("the_ground")
    for name, text in texts.items():
        assert NOTE_HEAD in text, name
        assert "may have been replaced" in text, name
    if break_it is _damage:
        assert "has 1 unreadable line" in texts["full"]


# ── inspect_claim and season_review ──────────────────────────────────────────


def _claim_of_newest(mem: ExperientialMemory) -> str:
    rows = [
        json.loads(line)
        for p in sorted((mem.root / "insights" / "fixture-gt").glob("*.jsonl"))
        for line in p.read_text().splitlines()
        if line.strip()
    ]
    return derive_claim_id([r for r in rows if r.get("supersedes")][0])


def _break(root: Path, state: str) -> None:
    ledger = root / "chronicle" / "supersessions.jsonl"
    if state == "damaged":
        _damage(root)
    elif state == "missing":
        _remove(root)
    elif state == "not-utf8":
        with open(ledger, "ab") as f:
            f.write(b"\xff\xfe\n")


def _rows(mem: ExperientialMemory) -> list[dict]:
    return [
        json.loads(line)
        for p in sorted((mem.root / "insights" / "fixture-gt").glob("*.jsonl"))
        for line in p.read_text().splitlines()
        if line.strip()
    ]


def test_inspect_claim_on_a_clean_ledger_reads_as_before(tmp_path):
    """Runs on the starting commit too (a positive control)."""
    from sovereign_stack.provenance_tools import inspect_claim

    root, mem = _store(tmp_path, ground=False)
    ledger = root / "chronicle" / "supersessions.jsonl"
    old_row, new_row = _rows(mem)
    old_id, new_id = derive_claim_id(old_row), derive_claim_id(new_row)
    rep_new = inspect_claim(new_id, chronicle_root=root / "chronicle", ledger_path=ledger)
    assert set(rep_new) == {
        "claim_id",
        "found",
        "integrity",
        "location",
        "entry",
        "receipts",
        "supersedes",
        "lineage",
        "ledger_vs_breadcrumb",
    }
    assert rep_new["supersedes"] == [old_id]
    assert rep_new["ledger_vs_breadcrumb"] == "consistent"
    rep_old = inspect_claim(old_id, chronicle_root=root / "chronicle", ledger_path=ledger)
    assert rep_old["superseded_by"] == new_id
    assert "undetermined" not in json.dumps(rep_new) + json.dumps(rep_old)


@pytest.mark.parametrize("state", ["damaged", "missing", "not-utf8"])
def test_inspect_claim_never_asserts_a_negative_from_a_partial_ledger(tmp_path, state):
    from sovereign_stack.provenance_tools import inspect_claim

    root, mem = _store(tmp_path, ground=False)
    ledger = root / "chronicle" / "supersessions.jsonl"
    old_row, new_row = _rows(mem)
    old_id, new_id = derive_claim_id(old_row), derive_claim_id(new_row)
    _break(root, state)
    rep = inspect_claim(new_id, chronicle_root=root / "chronicle", ledger_path=ledger)
    cond = rep["supersession_ledger"]
    assert cond["state"] == ("missing" if state == "missing" else "damaged")
    assert cond["note"].startswith(NOTE_HEAD)
    u = cond["undetermined"]
    assert u.startswith("undetermined (")
    # The newer claim: "not replaced" and "breadcrumb agrees" cannot be asserted.
    assert rep["superseded_by"] == u
    assert rep["ledger_vs_breadcrumb"] == u
    # Fields that do not depend on the ledger are untouched.
    assert rep["integrity"] == "verified" and rep["receipts"] == []
    if state == "missing":
        # Nothing readable: "supersedes nothing" cannot be asserted either.
        assert rep["supersedes"] == u
        assert "missing" in u
    else:
        # A readable record's POSITIVE finding stands.
        assert rep["supersedes"] == [old_id]
        assert "1 unreadable line" in u
        rep_old = inspect_claim(old_id, chronicle_root=root / "chronicle", ledger_path=ledger)
        assert rep_old["superseded_by"] == new_id


def test_season_review_on_a_clean_ledger_reads_as_before(tmp_path):
    """Runs on the starting commit too (a positive control)."""
    from sovereign_stack.seasons import season_review

    root, _ = _store(tmp_path, ground=False)
    out = season_review(
        chronicle_root=root / "chronicle",
        families_path=tmp_path / "families.jsonl",
        policies_path=tmp_path / "policies.jsonl",
    )
    assert NOTE_HEAD not in out and "withheld" not in out
    assert "none — no marker-bearing entries overlap an unledgered predecessor." in out


@pytest.mark.parametrize("state", ["damaged", "not-utf8"])
def test_season_review_withholds_candidates_on_a_damaged_ledger(tmp_path, state):
    from sovereign_stack.seasons import season_review

    root, _ = _store(tmp_path, ground=False)
    _break(root, state)
    out = season_review(
        chronicle_root=root / "chronicle",
        families_path=tmp_path / "families.jsonl",
        policies_path=tmp_path / "policies.jsonl",
    )
    assert f"{NOTE_HEAD} has 1 unreadable line" in out
    assert "withheld: the replaced-by ledger is damaged" in out
    assert "2. " in out  # the rest of the digest runs


# ── a forged key on disk never speaks for this read ──────────────────────────


def _forge(mem: ExperientialMemory) -> None:
    d = mem.root / "insights" / "fixture-forged"
    d.mkdir(parents=True, exist_ok=True)
    row = {
        "timestamp": "2026-11-30T12:00:00+00:00",
        "domain": "fixture-forged",
        "content": "a made-up forged row",
        "intensity": 0.95,
        "layer": "ground_truth",
        "session_id": "fixture",
        "_supersession_ledger_state": "damaged",
        "_supersession_ledger_unreadable_lines": "<script>made-up</script>",
    }
    (d / "f.jsonl").write_text(json.dumps(row) + "\n")


def test_a_forged_key_on_a_clean_ledger_prints_nothing(tmp_path):
    root, mem = _store(tmp_path)
    _forge(mem)
    texts = _texts(root)
    for name, text in texts.items():
        assert NOTE_HEAD not in text, name
        assert "<script>" not in text, name
    for e in mem.recall_insights(domain="fixture-forged", limit=5):
        assert not any(k.startswith("_supersession_ledger_") for k in e)


def test_a_forged_key_on_a_damaged_ledger_shows_this_reads_count(tmp_path):
    root, mem = _store(tmp_path)
    _forge(mem)
    _damage(root)
    _damage(root)
    full = _texts(root)["full"]
    assert "has 2 unreadable lines" in full and "<script>" not in full
    for e in mem.recall_insights(domain="fixture-forged", limit=5):
        assert e["_supersession_ledger_unreadable_lines"] == 2


def test_the_helper_refuses_unknown_states_and_bad_counts():
    for bad in ("<x>", -1, True, 1.5, [1]):
        assert supersession_ledger_note([_marker("damaged", bad)]) is None
    assert supersession_ledger_note([{"_supersession_ledger_state": "made-up"}]) is None
