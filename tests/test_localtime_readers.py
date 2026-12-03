"""
The readers after the record stamps local time (Local Time Law, part 3;
2026-12-02): every tool that lists, sorts, windows or counts gives the order of
the MOMENTS, whatever spelling each stamp has.

(test 2) the hour that repeats when New York's clocks go back: two entries an
hour apart keep their true order. (test 3) a made-up record holding old UTC
stamps (Z and +00:00), zone-less stamps and new local stamps around a local
midnight: orders and windows follow the moments, and a window given as one
local day returns exactly that day. Plus the three readers T1 found comparing
TEXT (attribution, the gate census, the owner's inbox; the inbox test is in
bridge/tests). Made-up owner settings, temporary roots, made-up entries.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sovereign_stack import instants
from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import ExperientialMemory
from tests.test_localtime_record import _Clock
from tests.test_localtime_stamps import ZONES, _set_owner_zone


@pytest.fixture(autouse=True)
def _fresh_zone_cache():
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


# ── (test 2) the repeated hour ──────────────────────────────────────────────

FIRST = datetime(2026, 11, 1, 5, 30, 0, 123456, tzinfo=timezone.utc)  # 1:30 AM EDT
SECOND = datetime(2026, 11, 1, 6, 30, 0, 123456, tzinfo=timezone.utc)  # 1:30 AM EST
# THE TEXT TRAP. "-04:00" and "-05:00" at one wall clock sort the same way as
# text and as moments, so the pair alone cannot catch a text sort. A third row,
# in the old writers' UTC spelling, lies BETWEEN them in time (06:00 UTC =
# 1:00 AM EST, after 1:30 AM EDT) but sorts LAST as text.
MIDDLE_UTC = "2026-11-01T06:00:00+00:00"
NEWEST_FIRST = ["second", "middle", "first"]


@pytest.fixture()
def repeated_hour(monkeypatch, tmp_path):
    """Written by the tip's own writers at 1:30 AM twice, plus the middle row
    in the old UTC spelling in every store the readers read."""
    _set_owner_zone(monkeypatch, tmp_path / "o", "America/New_York")
    clock = _Clock(monkeypatch, FIRST)
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    engine = HandoffEngine(str(tmp_path / "s"))
    mem.record_open_thread("A made-up question?", domain="made-up", session_id="s")
    tid = mem.get_open_threads(limit=5)[0]["thread_id"]
    for label, moment in (("first", FIRST), ("second", SECOND)):
        clock.at(moment)
        mem.record_insight(domain="made-up", content=label, session_id=f"s-{label}")
        mem.record_learning("made-up", label, applies_to="made-up", session_id="s")
        mem.touch_thread(tid, label, instance_id="made-up-seat")
        engine.write(note=label, source_instance="made-up-seat", source_session_id="s")
    old = {"timestamp": MIDDLE_UTC}
    (mem.insights_dir / "made-up" / "s-middle.jsonl").write_text(
        json.dumps({**old, "domain": "made-up", "content": "middle", "layer": "hypothesis"}) + "\n"
    )
    with open(mem.learnings_dir / "made-up.jsonl", "a") as f:
        f.write(json.dumps({**old, "what_happened": "x", "what_learned": "middle"}) + "\n")
    with open(mem.thread_touches_file, "a") as f:
        f.write(json.dumps({**old, "thread_id": tid, "note": "middle"}) + "\n")
    clock.at(datetime(2026, 11, 1, 6, 0, tzinfo=timezone.utc))
    rec = engine.write(note="middle", source_instance="made-up-seat", source_session_id="s")
    stored = json.loads(Path(rec["_path"]).read_text())
    stored["timestamp"] = MIDDLE_UTC
    Path(rec["_path"]).write_text(json.dumps(stored, indent=2))
    return mem, engine


def test_the_two_stamps_read_the_same_wall_clock_with_two_offsets(repeated_hour):
    mem, _engine = repeated_hour
    rows = [r for r in mem.recall_insights(limit=10, order="oldest") if r["content"] != "middle"]
    assert [r["timestamp"][11:19] for r in rows] == ["01:30:00", "01:30:00"]
    assert [r["timestamp"][-6:] for r in rows] == ["-04:00", "-05:00"]


def test_every_reader_keeps_the_true_order_in_the_repeated_hour(repeated_hour):
    mem, engine = repeated_hour
    stamps = [r["timestamp"] for r in mem.recall_insights(limit=10, order="oldest")]
    assert sorted(stamps) != stamps  # text order is wrong here, so this test can fail
    assert [r["content"] for r in mem.recall_insights(limit=10)] == NEWEST_FIRST
    assert [r["content"] for r in mem.recall_insights(limit=10, order="oldest")] == NEWEST_FIRST[
        ::-1
    ]
    assert [t["note"] for t in mem.get_thread_touches()] == NEWEST_FIRST
    assert [r["what_learned"] for r in mem.check_mistakes("")] == NEWEST_FIRST
    assert [h["note"] for h in engine.all()] == NEWEST_FIRST
    assert [h["note"] for h in engine.unconsumed()] == NEWEST_FIRST
    assert [h["note"] for h in engine.unsigned_by("made-up-reader")] == NEWEST_FIRST


def test_a_window_inside_the_repeated_hour_takes_only_the_moments_it_names(repeated_hour):
    mem, _engine = repeated_hour
    got = mem.recall_insights(
        limit=10, order="oldest", start_date="2026-11-01T06:00:00Z", end_date="2026-11-01T07:00:00Z"
    )
    assert [r["content"] for r in got] == ["middle", "second"]


# ── (test 3) a mixed record around a local midnight ─────────────────────────

# label -> stored stamp. New York midnight 12-02 -> 12-03 is 05:00 UTC on 12-03.
MIXED = {
    "F_utc_z_prev_ny_day": "2026-12-02T04:59:59Z",  # 23:59:59 on 12-01 in New York
    "E_local_ny_start": "2026-12-02T00:00:00.000001-05:00",
    "A_utc_offset": "2026-12-02T23:50:00+00:00",  # 18:50 on 12-02 in New York
    "B_utc_z_late": "2026-12-03T04:59:00Z",  # 23:59 on 12-02 in New York
    "C_zone_less": "2026-12-02T23:59:30",  # New York wall clock (stored-stamp rule)
    "D_local_next_day": "2026-12-03T00:00:10.500000-05:00",
    "G_local_kolkata": "2026-12-02T10:00:00.250000+05:30",  # 04:30 UTC on 12-02
}
MOMENT_ORDER = sorted(MIXED, key=lambda k: instants.parse_stamp(MIXED[k]))


def _write_mixed(mem: ExperientialMemory) -> None:
    for i, (label, stamp) in enumerate(MIXED.items()):
        shard = mem.insights_dir / "made-up" / f"shard{i}.jsonl"
        shard.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "timestamp": stamp,
            "domain": "made-up",
            "content": label,
            "intensity": 0.5,
            "layer": "hypothesis",
        }
        shard.write_text(json.dumps(row) + "\n")
        with open(mem.threads_dir / "made-up.jsonl", "a") as f:
            f.write(
                json.dumps(
                    {
                        "timestamp": stamp,
                        "thread_id": f"t{i}",
                        "question": label,
                        "domain": "made-up",
                    }
                )
                + "\n"
            )
        with open(mem.learnings_dir / "made-up.jsonl", "a") as f:
            f.write(
                json.dumps(
                    {
                        "timestamp": stamp,
                        "what_happened": "x",
                        "what_learned": label,
                        "applies_to": "made-up",
                    }
                )
                + "\n"
            )
        with open(mem.thread_touches_file, "a") as f:
            f.write(json.dumps({"timestamp": stamp, "thread_id": "t0", "note": label}) + "\n")


def test_the_mixed_record_is_not_in_text_order():
    """Guard: the made-up record would come out wrong if any reader sorted text."""
    assert sorted(MIXED, key=lambda k: MIXED[k]) != MOMENT_ORDER


@pytest.mark.parametrize("zone", ZONES)
def test_every_list_and_sort_follows_the_moments(zone, monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "o", zone)
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    _write_mixed(mem)
    newest = list(reversed(MOMENT_ORDER))
    assert [r["content"] for r in mem.recall_insights(limit=20, order="oldest")] == MOMENT_ORDER
    assert [r["content"] for r in mem.recall_insights(limit=20)] == newest
    assert [t["question"] for t in mem.get_open_threads(limit=20)] == newest
    assert [r["what_learned"] for r in mem.check_mistakes("", limit=20)] == newest
    assert [t["note"] for t in mem.get_thread_touches()] == newest


def _local_day(zone: str, day: str) -> tuple[datetime, datetime]:
    start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(zone))
    return start, start + timedelta(days=1)


@pytest.mark.parametrize(
    "zone, want",
    [
        ("America/New_York", ["E_local_ny_start", "A_utc_offset", "B_utc_z_late", "C_zone_less"]),
        ("Asia/Kolkata", ["G_local_kolkata", "F_utc_z_prev_ny_day", "E_local_ny_start"]),
    ],
)
def test_a_window_of_one_local_day_returns_exactly_that_day(zone, want, monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "o", zone)
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    _write_mixed(mem)
    start, end = _local_day(zone, "2026-12-02")
    by_hand = [k for k in MOMENT_ORDER if start <= instants.parse_stamp(MIXED[k]) < end]
    assert by_hand == want  # the literal list above is the local day, checked by hand
    got = mem.recall_insights(
        limit=20, order="oldest", start_date="2026-12-02", end_date="2026-12-02"
    )
    assert [r["content"] for r in got] == want


# ── the three readers T1 found comparing text ───────────────────────────────


def test_attribution_counts_by_moment_not_text(tmp_path):
    """Window = 7 days back from `now`. Two entries inside it are spelt in the
    owner's local time with a negative offset, so their TEXT sorts before the
    UTC cutoff text although their MOMENT is inside the window; one entry just
    outside the window is spelt in UTC."""
    from sovereign_stack.attribution import measure_attribution

    now = datetime(2026, 12, 10, 3, 0, 0, tzinfo=timezone.utc)
    shard = tmp_path / "chronicle" / "insights" / "made-up" / "s.jsonl"
    shard.parent.mkdir(parents=True)
    rows = [
        # cutoff = 2026-12-03T03:00:00+00:00
        {"timestamp": "2026-12-02T23:30:00-05:00", "content": "in, local", "source_instance": "a"},
        {"timestamp": "2026-12-02T22:15:00.5-05:00", "content": "in, local, no author"},
        {"timestamp": "2026-12-03T02:59:00+00:00", "content": "out, utc", "source_instance": "b"},
    ]
    shard.write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = measure_attribution(now, root=tmp_path)
    assert got["entries_in_window"] == 2
    assert got["attributed"] == 1 and got["anonymous"] == 1
    assert got["entries_after_cutover"] == 2


def test_gate_census_picks_the_oldest_pending_by_moment(monkeypatch):
    import bridge_core.cli as cli

    from sovereign_stack import gate_census

    rows = [
        # Text order would pick the first as oldest; the moment says the second.
        {"status": "pending", "tool": "propose_insight", "timestamp": "2026-12-02T20:00:00-05:00"},
        {"status": "pending", "tool": "propose_insight", "timestamp": "2026-12-02T23:00:00+00:00"},
    ]

    class FakeOps:
        def __init__(self, source):
            pass

        def list(self, status):
            return rows

    monkeypatch.setattr(cli, "_SubstrateOps", FakeOps)
    now = datetime(2026, 12, 9, 0, 0, 0, tzinfo=timezone.utc)
    out = gate_census._measure_substrate("made-up", now)
    assert out["oldest_pending_date"] == "2026-12-02"
    assert out["oldest_pending_age_days"] == 6  # from 23:00 UTC on 12-02, not 01:00 UTC on 12-03
