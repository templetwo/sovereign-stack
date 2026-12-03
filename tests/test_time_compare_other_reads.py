"""
Every read outside recall_insights that orders, bounds or picks "newest" by a
stored stamp compares the MOMENT, not the text (2026-12-01).

One pair of made-up stamps drives most of these tests:

    EARLY = "2026-12-01T00:30:00Z"        -> 00:30 UTC on 12-01
    LATE  = "2026-11-30T20:00:00-05:00"   -> 01:00 UTC on 12-01

LATE is the later moment but the EARLIER text, so every text sort gets the
pair backwards. All stores are temporary roots holding made-up content.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

EARLY = "2026-12-01T00:30:00Z"
LATE = "2026-11-30T20:00:00-05:00"
NAIVE_LATER = "2026-11-30T20:15:00"  # zone-less New York: 01:15 UTC on 12-01


def _jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


# ── memory.py ──────────────────────────────────────────────────────────────


@pytest.fixture()
def mem(tmp_path):
    from sovereign_stack.memory import ExperientialMemory

    return ExperientialMemory(root=str(tmp_path / ".sovereign" / "chronicle"))


def test_get_open_threads_newest_first_by_moment(mem):
    _jsonl(
        mem.threads_dir / "work.jsonl",
        [
            {"question": "early", "timestamp": EARLY, "domain": "work", "thread_id": "t1"},
            {"question": "late", "timestamp": LATE, "domain": "work", "thread_id": "t2"},
        ],
    )
    got = [t["question"] for t in mem.get_open_threads(limit=10)]
    assert got == ["late", "early"]


def test_thread_touches_newest_first_by_moment(mem):
    _jsonl(
        mem.thread_touches_file,
        [
            {"thread_id": "t1", "timestamp": EARLY, "note": "early"},
            {"thread_id": "t1", "timestamp": LATE, "note": "late"},
        ],
    )
    assert [t["note"] for t in mem.get_thread_touches()] == ["late", "early"]


def test_check_mistakes_newest_first_by_moment(mem):
    _jsonl(
        mem.learnings_dir / "l.jsonl",
        [
            {"what_happened": "x", "what_learned": "early", "applies_to": "g", "timestamp": EARLY},
            {"what_happened": "x", "what_learned": "late", "applies_to": "g", "timestamp": LATE},
        ],
    )
    assert [r["what_learned"] for r in mem.check_mistakes("")] == ["late", "early"]


def test_read_recent_jsonl_newest_first_by_moment(mem, tmp_path):
    d = tmp_path / "recent"
    _jsonl(d / "r.jsonl", [{"n": "early", "timestamp": EARLY}, {"n": "late", "timestamp": LATE}])
    assert [r["n"] for r in mem._read_recent_jsonl(d, 10)] == ["late", "early"]


def test_list_exchanges_newest_first_by_moment(mem, monkeypatch):
    monkeypatch.setattr(
        mem,
        "_read_archive_index",
        lambda: [
            {"archive_id": "early", "timestamp": EARLY},
            {"archive_id": "late", "timestamp": LATE},
        ],
    )
    assert [r["archive_id"] for r in mem.list_exchanges()] == ["late", "early"]


def test_triage_tie_breaks_by_moment(mem):
    # Two threads with identical scoring inputs (same age bucket, no tags):
    # the tie-break is the moment. The later one is written in -05:00, whose
    # text always sorts before the +00:00 spelling of a nearby moment.
    from datetime import timedelta

    now = datetime.now(timezone.utc).replace(microsecond=0)
    later = (now + timedelta(seconds=1)).astimezone(timezone(timedelta(hours=-5))).isoformat()
    _jsonl(
        mem.threads_dir / "work.jsonl",
        [
            {
                "question": "q-early",
                "timestamp": now.isoformat(),
                "domain": "work",
                "thread_id": "t1",
            },
            {"question": "q-late", "timestamp": later, "domain": "work", "thread_id": "t2"},
        ],
    )
    got = [r["question"] for r in mem.triage_threads(limit=10)]
    assert got == ["q-late", "q-early"]


# ── handoff.py ─────────────────────────────────────────────────────────────


def _handoff(root: Path, name: str, stamp: str, note: str, **extra) -> None:
    d = root / "handoffs"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"timestamp": stamp, "note": note, "source_instance": "seat", "thread": "t"}
    rec.update(extra)
    (d / name).write_text(json.dumps(rec))


def test_handoffs_newest_first_by_moment(tmp_path):
    from sovereign_stack.handoff import HandoffEngine

    root = tmp_path / ".sovereign"
    _handoff(root, "a.json", EARLY, "early")
    _handoff(root, "b.json", LATE, "late")
    _handoff(root, "c.json", NAIVE_LATER, "naive-later")
    eng = HandoffEngine(str(root))
    want = ["naive-later", "late", "early"]
    assert [r["note"] for r in eng.unconsumed()] == want
    assert [r["note"] for r in eng.all()] == want
    assert [r["note"] for r in eng.unsigned_by("reader-x")] == want


# ── policies.py ────────────────────────────────────────────────────────────


def test_current_policies_lists_newest_first_by_moment(tmp_path):
    from sovereign_stack.policies import PolicyRegistry

    path = tmp_path / "policies.jsonl"
    _jsonl(
        path,
        [
            {"policy_id": "pol_early", "status": "active", "timestamp": EARLY, "title": "Early"},
            {"policy_id": "pol_late", "status": "active", "timestamp": LATE, "title": "Late"},
        ],
    )
    text = PolicyRegistry(path).current_policies()
    assert text.index("pol_late") < text.index("pol_early")


# ── nape_daemon.py ─────────────────────────────────────────────────────────


def test_current_honks_newest_first_by_moment(tmp_path):
    from sovereign_stack.nape_daemon import NapeDaemon

    nd = NapeDaemon(str(tmp_path / ".sovereign"))
    _jsonl(
        nd._honks_path,
        [
            {"honk_id": "early", "timestamp": EARLY, "session_id": "s", "level": "sharp"},
            {"honk_id": "late", "timestamp": LATE, "session_id": "s", "level": "sharp"},
        ],
    )
    assert [h["honk_id"] for h in nd.current_honks(None)] == ["late", "early"]


def test_repeated_mistake_reads_learning_order_by_moment(tmp_path):
    from sovereign_stack.nape_daemon import NapeDaemon

    nd = NapeDaemon(str(tmp_path / ".sovereign"))
    # The learning was recorded AFTER the earlier error by moment (LATE) but
    # its text sorts before the error's (EARLY): no honk is owed.
    obs = [
        {
            "tool_name": "do_thing",
            "timestamp": EARLY,
            "result_str": "error: failed",
            "session_id": "s",
        },
        {"tool_name": "record_learning", "timestamp": LATE, "result_str": "ok", "session_id": "s"},
        {
            "tool_name": "do_thing",
            "timestamp": "2026-12-01T02:00:00Z",
            "result_str": "error: failed",
            "session_id": "s",
        },
    ]
    assert nd._detect_repeated_mistake(obs[-1], obs) == []


# ── witness.py / ground.py ─────────────────────────────────────────────────


def test_ground_boot_rows_newest_occurred_at_first():
    from sovereign_stack.witness import ground_boot_rows

    rows = ground_boot_rows(
        [{"n": "early", "occurred_at": EARLY}, {"n": "late", "occurred_at": LATE}]
    )
    assert [r["n"] for r in rows] == ["late", "early"]


def test_render_uncertainties_newest_first_by_moment():
    from sovereign_stack.witness import render_uncertainties

    lines = render_uncertainties(
        [
            {"question": "early-marker", "timestamp": EARLY},
            {"question": "late-marker", "timestamp": LATE},
        ],
        limit=1,
    )
    text = "\n".join(lines)
    assert "late-marker" in text and "early-marker" not in text


def test_the_ground_orders_catches_by_moment(tmp_path):
    from sovereign_stack.ground import the_ground

    chron = tmp_path / ".sovereign" / "chronicle"
    _jsonl(
        chron / "insights" / "the-ground,made-up" / "c.jsonl",
        [
            {
                "timestamp": EARLY,
                "domain": "the-ground,made-up",
                "content": "catch-early",
                "occurred_at": EARLY,
                "direction": "x",
            },
            {
                "timestamp": LATE,
                "domain": "the-ground,made-up",
                "content": "catch-late",
                "occurred_at": LATE,
                "direction": "x",
            },
        ],
    )
    text = the_ground(limit=1, chronicle_root=chron)
    assert "catch-late" in text and "catch-early" not in text
    assert f"{EARLY} to {LATE}" in text


# ── seasons.py ─────────────────────────────────────────────────────────────


def test_family_state_label_from_latest_moment():
    from sovereign_stack.seasons import family_state

    fold = {
        "t1": {
            "family_id": "f",
            "label": "late-label",
            "primary_thread_id": "t1",
            "timestamp": LATE,
        },
        "t2": {
            "family_id": "f",
            "label": "early-label",
            "primary_thread_id": "t2",
            "timestamp": EARLY,
        },
    }
    assert family_state(fold)["f"]["label"] == "late-label"


def test_season_threads_newest_first_by_moment(tmp_path):
    from sovereign_stack.seasons import _load_threads_readonly

    chron = tmp_path / "chronicle"
    _jsonl(
        chron / "open_threads" / "w.jsonl",
        [{"question": "early", "timestamp": EARLY}, {"question": "late", "timestamp": LATE}],
    )
    assert [t["question"] for t in _load_threads_readonly(chron)] == ["late", "early"]


# ── provenance.py ──────────────────────────────────────────────────────────


def test_walk_lineage_orders_predecessors_by_moment(tmp_path, monkeypatch):
    from sovereign_stack import provenance

    stamps = {"p-early": EARLY, "p-late": LATE, "self": "2026-12-01T03:00:00Z"}
    monkeypatch.setattr(
        provenance,
        "_lineage_row",
        lambda cid, role, fold, root: {"claim_id": cid, "role": role, "timestamp": stamps.get(cid)},
    )
    fold = {
        "p-late": {"action": "supersede", "successor_id": "self"},
        "p-early": {"action": "supersede", "successor_id": "self"},
    }
    rows = provenance.walk_lineage("self", fold, tmp_path)
    assert [r["claim_id"] for r in rows] == ["p-early", "p-late", "self"]


# ── reflections.py / comms.py ──────────────────────────────────────────────


def test_reflections_newest_first_by_moment(tmp_path):
    from sovereign_stack.reflections import _iter_all_records

    _jsonl(
        tmp_path / "2026-12-01.jsonl",
        [
            {"id": "early", "observation": "o", "timestamp": EARLY},
            {"id": "late", "observation": "o", "timestamp": LATE},
        ],
    )
    assert [r.id for r in _iter_all_records(tmp_path)] == ["late", "early"]


def test_comms_acks_newest_first_by_moment(tmp_path, monkeypatch):
    from sovereign_stack import comms

    monkeypatch.setattr(comms, "COMMS_DIR", tmp_path)
    _jsonl(
        tmp_path / comms.ACKS_FILE,
        [
            {"message_id": "m", "instance_id": "early", "timestamp": EARLY},
            {"message_id": "m", "instance_id": "late", "timestamp": LATE},
        ],
    )
    assert [a["instance_id"] for a in comms.get_acknowledgments()] == ["late", "early"]


# ── reflexive.py ───────────────────────────────────────────────────────────


def test_top_uncertainty_is_the_oldest_moment(tmp_path):
    from sovereign_stack.reflexive import PerTurnPriors, ReflexiveSurface

    root = tmp_path / ".sovereign"
    root.mkdir()
    pft = PerTurnPriors(
        ReflexiveSurface(root),
        root,
        uncertainty_fn=lambda: [
            {"what": "late", "timestamp": LATE},
            {"what": "early", "timestamp": EARLY},
        ],
    )
    assert pft._top_uncertainty()["what"] == "early"


def test_reflexive_score_ties_break_by_moment(tmp_path):
    from sovereign_stack.reflexive import ReflexiveSurface

    root = tmp_path / ".sovereign"
    root.mkdir()
    surf = ReflexiveSurface(root)
    items = [
        {"domain": "alpha", "timestamp": EARLY, "n": "early"},
        {"domain": "alpha", "timestamp": LATE, "n": "late"},
    ]
    out = surf._score_and_sort(items, ["alpha"], None, "domain", [])
    assert [r["n"] for r in out] == ["late", "early"]


# ── arrival_state.py / lived.py / dashboard_readers.py ─────────────────────


def test_arrival_parse_ts_reads_zone_less_as_new_york():
    from sovereign_stack.arrival_state import _max_ts, _parse_ts

    assert _parse_ts("2026-11-30T20:00:00") == datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
    assert _parse_ts(EARLY) == datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)
    # A naive handoff stamp at 19:45 New York (00:45 UTC) is NEWER than 00:30Z.
    raw, _ = _max_ts([EARLY, "2026-11-30T19:45:00"])
    assert raw == "2026-11-30T19:45:00"


def test_lived_unreadable_stamp_never_dates_the_block():
    from sovereign_stack.lived import _usable_timestamp

    assert _usable_timestamp({"timestamp": "not-a-date-at-all"}) is None
    assert _usable_timestamp({"timestamp": LATE}) == LATE


def test_dashboard_open_threads_newest_first_by_moment(tmp_path, monkeypatch):
    from sovereign_stack import dashboard_readers

    root = tmp_path / ".sovereign"
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    _jsonl(
        root / "chronicle" / "open_threads" / "w.jsonl",
        [
            {"thread_id": "early", "question": "q", "timestamp": EARLY},
            {"thread_id": "late", "question": "q", "timestamp": NAIVE_LATER},
        ],
    )
    out = dashboard_readers.read_open_threads(limit=6)
    ids = [t["thread_id"] for t in out["threads"]] if "threads" in out else None
    assert ids == ["late", "early"]


# ── recall_arc.py ──────────────────────────────────────────────────────────


def test_recall_arc_is_ascending_by_moment(monkeypatch):
    from sovereign_stack import recall_arc

    def fake_call(tool, args, **_):
        if tool == "recall_insights" and args.get("query") == "lantern":
            return {
                "items": [
                    {"timestamp": LATE, "domain": "d", "content": "lantern late"},
                    {"timestamp": EARLY, "domain": "d", "content": "lantern early"},
                ]
            }
        return {"items": []}

    monkeypatch.setattr(recall_arc, "stack_call", fake_call)
    arc = recall_arc.recall_arc("lantern")
    assert [e["content"] for e in arc] == ["lantern early", "lantern late"]


# ── the remaining changed reads ────────────────────────────────────────────


def test_handoff_logs_newest_first_by_moment(tmp_path):
    from sovereign_stack.handoff import HandoffEngine

    eng = HandoffEngine(str(tmp_path / ".sovereign"))
    _jsonl(
        eng.root / "acted_on.jsonl",
        [
            {"handoff_path": "h.json", "timestamp": EARLY, "n": "early"},
            {"handoff_path": "h.json", "timestamp": LATE, "n": "late"},
        ],
    )
    _jsonl(
        eng.root / eng.SIGNATURES_LOG,
        [
            {"handoff_id": "h.json", "signer": "s", "timestamp": EARLY, "n": "early"},
            {"handoff_id": "h.json", "signer": "s", "timestamp": LATE, "n": "late"},
        ],
    )
    assert [r["n"] for r in eng.acted_on_records()] == ["late", "early"]
    assert [r["n"] for r in eng.signatures()] == ["late", "early"]


def test_coalesce_triaged_ties_break_by_moment():
    from sovereign_stack.seasons import coalesce_triaged

    threads = [
        {"thread_id": "a", "triage_score": 1.0, "timestamp": EARLY},
        {"thread_id": "b", "triage_score": 1.0, "timestamp": LATE},
        {"thread_id": "m1", "triage_score": 0.1, "timestamp": EARLY},
    ]
    fold = {"m1": {"family_id": "f", "label": "fam", "primary_thread_id": "m1", "timestamp": EARLY}}
    out = coalesce_triaged(threads, fold)
    assert [r["thread_id"] for r in out][:2] == ["b", "a"]


def test_post_fix_watches_newest_first_by_moment(tmp_path, monkeypatch):
    from sovereign_stack import post_fix_tools

    monkeypatch.setattr(post_fix_tools, "_post_fix_root", lambda: tmp_path / "post_fix")
    d = tmp_path / "post_fix" / "watches"
    d.mkdir(parents=True)
    for wid, stamp in (("pfw_early", EARLY), ("pfw_late", LATE)):
        (d / f"{wid}.json").write_text(
            json.dumps({"watch_id": wid, "status": "active", "created_at": stamp})
        )
    watches, skipped = post_fix_tools.list_watches_counted()
    assert skipped == 0
    assert [w["watch_id"] for w in watches] == ["pfw_late", "pfw_early"]


def test_signal_list_is_oldest_first_by_moment(monkeypatch):
    from types import SimpleNamespace

    from sovereign_stack import signal_ledger

    latest = {
        "late": {"signal_id": "late", "source": "x", "state": "open", "produced_at": LATE},
        "early": {"signal_id": "early", "source": "x", "state": "open", "produced_at": EARLY},
    }
    monkeypatch.setattr(
        signal_ledger, "load_state", lambda root=None: SimpleNamespace(latest=latest)
    )
    rows = signal_ledger.list_signals()
    assert [r["signal_id"] for r in rows] == ["early", "late"]


def test_context_retrieve_ties_break_by_moment(monkeypatch):
    import asyncio

    from sovereign_stack import metabolism

    # Older than the ten-day recency bonus and one shared focus word each:
    # equal scores, so the moment decides which one limit=1 keeps. The later
    # moment is written in -05:00, the earlier text.
    insights = [
        {"content": "lantern alpha", "timestamp": "2026-01-02T00:30:00Z", "_domain_dir": "d"},
        {"content": "lantern beta", "timestamp": "2026-01-01T20:00:00-05:00", "_domain_dir": "d"},
    ]
    monkeypatch.setattr(metabolism, "_load_all_insights", lambda: insights)
    monkeypatch.setattr(metabolism, "withhold_coupled", lambda xs: xs)
    out = asyncio.run(
        metabolism.handle_metabolism_tool(
            "context_retrieve", {"current_focus": "lantern", "limit": 1}
        )
    )
    text = out[0].text
    assert "lantern beta" in text and "lantern alpha" not in text


def test_resurfacer_digest_is_oldest_first_by_moment(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    import test_uncertainty_resurfacer as tur

    root = tmp_path / "s"
    (root / "daemons" / "halts").mkdir(parents=True)
    (root / "consciousness").mkdir()
    (root / "consciousness" / "uncertainty_log.json").write_text("{}")
    daemon, comms = tur.make_daemon(
        root,
        uncertainties=[
            {"marker_id": "late", "what": "marker-late", "timestamp": LATE, "confidence": 0.3},
            {"marker_id": "early", "what": "marker-early", "timestamp": EARLY, "confidence": 0.3},
        ],
    )
    daemon.run()
    body = comms.posts[0]["content"]
    assert body.index("marker-early") < body.index("marker-late")


def test_handoff_forward_links_newest_first_by_moment():
    from sovereign_stack.handoff import _forward_index_with_coverage

    records = [
        {"_path": "/x/c1.json", "supersedes": "orig.json", "timestamp": EARLY},
        {"_path": "/x/c2.json", "supersedes": "orig.json", "timestamp": LATE},
    ]
    index, malformed = _forward_index_with_coverage(records)
    assert malformed == []
    assert [s["handoff_id"] for s in index["orig.json"]] == ["c2.json", "c1.json"]


def test_season_review_predecessor_is_the_earlier_moment(tmp_path):
    from sovereign_stack.seasons import season_review

    chron = tmp_path / ".sovereign" / "chronicle"
    body = "lantern orchard quillfeather tally reads seven across the made up ledger"
    _jsonl(
        chron / "insights" / "made-up-a" / "a.jsonl",
        [{"timestamp": EARLY, "domain": "made-up-a", "content": "ORIGINAL " + body}],
    )
    _jsonl(
        chron / "insights" / "made-up-b" / "b.jsonl",
        [{"timestamp": LATE, "domain": "made-up-b", "content": "CORRECTED " + body}],
    )
    text = season_review(
        window_days=100000,
        chronicle_root=chron,
        families_path=tmp_path / "families.jsonl",
        policies_path=tmp_path / "policies.jsonl",
    )
    section = text[text.index("1. SUPERSESSION") :]
    assert section.index("ORIGINAL") < section.index("CORRECTED")


def test_season_review_markers_newest_first_by_moment(tmp_path):
    from sovereign_stack.seasons import season_review

    chron = tmp_path / ".sovereign" / "chronicle"
    one = "copper kettle whistle count holds nine beside the invented harbour"
    two = "violet ladder rung tally rests at four under the imaginary bridge"
    _jsonl(
        chron / "insights" / "made-up-p" / "p.jsonl",
        [
            {
                "timestamp": "2026-11-01T00:00:00+00:00",
                "domain": "made-up-p",
                "content": "P-ONE " + one,
            },
            {
                "timestamp": "2026-11-01T00:00:00+00:00",
                "domain": "made-up-p",
                "content": "P-TWO " + two,
            },
        ],
    )
    _jsonl(
        chron / "insights" / "made-up-m" / "m.jsonl",
        [
            # M-ONE is the earlier moment but the later text.
            {
                "timestamp": "2026-12-01T00:30:00+00:00",
                "domain": "made-up-m",
                "content": "CORRECTED M-ONE " + one,
            },
            {"timestamp": LATE, "domain": "made-up-m", "content": "CORRECTED M-TWO " + two},
        ],
    )
    text = season_review(
        window_days=100000,
        max_candidates=1,
        chronicle_root=chron,
        families_path=tmp_path / "families.jsonl",
        policies_path=tmp_path / "policies.jsonl",
    )
    section = text[text.index("1. SUPERSESSION") : text.index("2. ")]
    assert "M-TWO" in section and "M-ONE" not in section


def test_season_review_dormant_uses_the_latest_moment(tmp_path):
    from datetime import timedelta

    from sovereign_stack.seasons import season_review

    window = 30
    now = datetime.now(timezone.utc).replace(microsecond=0)
    a = now - timedelta(days=window + 1, hours=2)  # whole days old: window + 1
    b = a + timedelta(hours=4)  # whole days old: window; later moment
    a_txt = a.isoformat()  # +00:00
    b_txt = b.astimezone(timezone(timedelta(hours=-12))).isoformat()  # earlier text
    assert b_txt < a_txt
    chron = tmp_path / ".sovereign" / "chronicle"
    _jsonl(
        chron / "insights" / "made-up-quiet" / "q.jsonl",
        [
            {"timestamp": a_txt, "domain": "made-up-quiet", "content": "first"},
            {"timestamp": b_txt, "domain": "made-up-quiet", "content": "second"},
        ],
    )
    text = season_review(
        window_days=window,
        chronicle_root=chron,
        families_path=tmp_path / "families.jsonl",
        policies_path=tmp_path / "policies.jsonl",
    )
    assert "dormant: [made-up-quiet]" not in text
