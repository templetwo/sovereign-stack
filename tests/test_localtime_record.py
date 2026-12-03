"""
T3: the record's stamps (Local Time Law, part 3; 2026-12-02).

Every record writer stores the owner's local time WITH its offset, from the
one maker (stack_time.record_stamp); every id, key and file name keeps the
input it had before (one moment, two spellings). Made-up owner settings, made-
up entries, temporary roots, frozen clocks; writer tests run in two made-up
zones (America/New_York and Asia/Kolkata, +05:30).

Tests marked "(test N)" are the numbered checks this build was written to.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sovereign_stack import handoff as handoff_mod
from sovereign_stack import instants
from sovereign_stack import memory as memory_mod
from sovereign_stack import policies as policies_mod
from sovereign_stack import provenance as prov_mod
from sovereign_stack import seasons as seasons_mod
from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import DedupedInsightPath, ExperientialMemory
from sovereign_stack.policies import PolicyRegistry
from tests.test_localtime_stamps import WINTER, ZONES, _set_owner_zone

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "localtime_base_root" / "sovereign"
NY = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def _fresh_zone_cache():
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()


@pytest.fixture(params=ZONES)
def zone(request, monkeypatch, tmp_path):
    _set_owner_zone(monkeypatch, tmp_path / "owner-root", request.param)
    return request.param


class _Clock:
    """A frozen clock for every writer module at once; .at(moment) moves it."""

    def __init__(self, monkeypatch, moment):
        self.moment = moment
        clock = self

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is not None:
                    return clock.moment.astimezone(tz)
                return clock.moment.astimezone().replace(tzinfo=None)

        for mod in (memory_mod, handoff_mod, policies_mod, prov_mod, seasons_mod):
            monkeypatch.setattr(mod, "datetime", Frozen)

    def at(self, moment):
        self.moment = moment


@pytest.fixture()
def clock(monkeypatch):
    return _Clock(monkeypatch, WINTER)


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _want(moment, zone_name):
    return moment.astimezone(ZoneInfo(zone_name)).isoformat()


# ── (test 1) every record writer stores the zone's offset at that moment ────


def test_chronicle_writers_store_the_owner_zone_stamp(zone, clock, tmp_path):
    want = _want(WINTER, zone)
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))

    path = mem.record_insight(domain="made-up", content="a made-up insight", session_id="s1")
    assert _rows(Path(path))[-1]["timestamp"] == want

    path = mem.record_insight(
        domain="made-up", content="backdated", session_id="s1", original_timestamp="2026-06-19"
    )
    row = _rows(Path(path))[-1]
    assert row["timestamp"] == "2026-06-19"  # stored as the caller gave it (T5)
    assert row["occurred_at"] == want

    mem.record_learning(
        "made-up happening", "made-up lesson", applies_to="made-up", session_id="s1"
    )
    assert _rows(mem.learnings_dir / "made-up.jsonl")[-1]["timestamp"] == want

    mem.record_transformation("a", "b", "made-up trigger", session_id="s1")
    assert _rows(mem.transformations_dir / "transformations.jsonl")[-1]["timestamp"] == want

    mem.record_open_thread("Which made-up door?", domain="made-up", session_id="s1")
    thread = _rows(mem.threads_dir / "made-up.jsonl")[-1]
    assert thread["timestamp"] == want
    mem.touch_thread(thread["thread_id"], "made-up touch", instance_id="made-up-seat")
    assert _rows(mem.thread_touches_file)[-1]["timestamp"] == want
    mem.resolve_thread_by_id(thread["thread_id"], "made-up answer", session_id="s1")
    resolved = _rows(mem.threads_dir / "made-up.jsonl")[-1]
    assert resolved["resolved_at"] == want

    rec = mem.archive_exchange(content="made-up exchange", source="made-up-source", session_id="s1")
    assert rec["timestamp"] == want


def test_handoff_writers_store_the_owner_zone_stamp(zone, clock, tmp_path):
    want = _want(WINTER, zone)
    engine = HandoffEngine(str(tmp_path / "s"))
    rec = engine.write(
        note="made-up note", source_instance="made-up-seat", source_session_id="made-up-session"
    )
    stored = json.loads(Path(rec["_path"]).read_text())
    assert stored["timestamp"] == want
    assert engine.sign(rec["_path"], "made-up-reader")["timestamp"] == want
    assert engine.mark_acted_on(rec["_path"], "made-up-reader", "made-up act")["timestamp"] == want
    assert engine.retire(rec["_path"], "made-up-reader", "made-up reason")["timestamp"] == want
    assert engine.mark_consumed([rec["_path"]], "made-up-reader") == 1
    assert json.loads(Path(rec["_path"]).read_text())["consumed_at"] == want


def test_ledger_writers_store_the_owner_zone_stamp(zone, clock, tmp_path):
    want = _want(WINTER, zone)
    sup = prov_mod.build_supersession_record(
        action="revoke", superseded_id="a" * 64, reason="made-up reason"
    )
    assert sup["timestamp"] == want
    fam = seasons_mod.build_family_record(
        action="link",
        family_id=seasons_mod.generate_family_id("made-up family"),
        label="made-up family",
        member_thread_ids=["thread_20261203_003055_0123abcd"],
    )
    assert fam["timestamp"] == want
    pol = PolicyRegistry(tmp_path / "s" / "policies" / "policies.jsonl").set_policy(
        statement="A made-up rule.", domain="made-up", set_by="made-up-owner"
    )
    assert pol["timestamp"] == want
    # The policy id keeps the UTC date it always had (class d): 12-03 in UTC,
    # while New York's stamp says 12-02.
    assert pol["policy_id"].startswith("pol_20261203_")


def test_a_superseding_entry_and_its_ledger_row_share_the_local_stamp(zone, clock, tmp_path):
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    clock.at(WINTER - timedelta(minutes=5))
    first = mem.record_insight(
        domain="made-up", content="first", session_id="s1", return_claim_id=True
    )
    clock.at(WINTER)
    mem.record_insight(
        domain="made-up",
        content="second",
        session_id="s1",
        supersedes=[first.claim_id],
        carry_forward_summary="made-up carry",
        return_claim_id=True,
    )
    ledger = _rows(mem.supersessions_path)
    assert ledger[-1]["timestamp"] == _want(WINTER, zone)


# ── proposals (bridge_core and openai_bridge) ───────────────────────────────


@pytest.fixture()
def bridge_ctx(tmp_path, monkeypatch):
    from bridge_core.context import BridgeContext
    from bridge_core.rings import CANONICAL_COMMIT_TARGETS, CANONICAL_RING_1, CANONICAL_RING_2

    return BridgeContext(
        substrate="grok-xai",
        pending_writes_dir=tmp_path / "pending_writes",
        audit_dir=tmp_path / "audit",
        sessions_dir=tmp_path / "sessions",
        ring_1_tools=CANONICAL_RING_1,
        ring_2_tools=CANONICAL_RING_2,
        commit_targets=dict(CANONICAL_COMMIT_TARGETS),
        bridge_rest_url="http://127.0.0.1:1",
        bridge_rest_token_env="LOCALTIME_TEST_UNSET_ENV",
    )


def _freeze_module(monkeypatch, module, moment):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(module, "datetime", Frozen)


def test_bridge_core_proposal_stamps_are_local_and_its_file_name_stays_utc(
    zone, bridge_ctx, monkeypatch
):
    import bridge_core.pending_writes as pw

    _freeze_module(monkeypatch, pw, WINTER)
    want = _want(WINTER, zone)
    args = {"content": "a made-up proposal", "domain": "made-up"}
    p = pw.create_pending_write(bridge_ctx, "propose_insight", args, source_instance="made-up-seat")
    (path,) = list(bridge_ctx.pending_writes_dir.glob("*.json"))
    assert json.loads(path.read_text())["timestamp"] == want
    # File name: the UTC digits it always had (12-03 00:30:55), same shape.
    assert path.name.startswith("2026-12-03T00-30-55_propose_insight_")
    approved = pw.approve_pending_write(bridge_ctx, p.proposal_id, approved_by="made-up-reviewer")
    assert approved.reviewed_at == want
    p2 = pw.create_pending_write(
        bridge_ctx, "propose_insight", dict(args, content="another"), source_instance="made-up-seat"
    )
    rejected = pw.reject_pending_write(
        bridge_ctx, p2.proposal_id, "made-up reason", rejected_by="made-up-reviewer"
    )
    assert rejected.reviewed_at == want


from tests.test_ring2_post_v121_regressions import openai_tmp  # noqa: E402,F401


@pytest.mark.usefixtures("openai_tmp")
def test_openai_proposal_stamp_is_local_and_its_file_name_stays_utc(zone, monkeypatch):
    import openai_bridge.pending_writes as opw

    _freeze_module(monkeypatch, opw, WINTER)
    p = opw.create_pending_write(
        "propose_insight",
        {"content": "a made-up proposal", "domain": "made-up"},
        source_instance="made-up-seat",
    )
    assert p.timestamp == _want(WINTER, zone)
    names = [x.name for x in opw._pending_dir().glob("*.json")]
    assert len(names) == 1 and names[0].startswith("2026-12-03T00-30-55_propose_insight_")


# ── ids and keys: same shape, unique per moment, unchanged per moment ───────


def test_thread_ids_and_shard_names_keep_the_utc_digits(zone, clock, tmp_path):
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    mem.record_open_thread("Which made-up gate?", domain="made-up")
    t = _rows(mem.threads_dir / "made-up.jsonl")[-1]
    assert t["thread_id"].startswith("thread_20261203_003055_")
    assert t["session_id"] == "session_20261203_003055"
    path = mem.record_insight(domain="made-up", content="no session given")
    assert Path(path).name == "session_20261203_003055.jsonl"


def test_the_repeated_hour_gives_two_thread_ids_and_two_true_stamps(monkeypatch, tmp_path, clock):
    """New York, 2026-11-01: 05:30 UTC and 06:30 UTC are both 1:30 AM local.
    Local digits would give the same question one thread id twice; the id
    keeps the UTC digits, so the two stay apart, and the stamps keep both
    offsets."""
    _set_owner_zone(monkeypatch, tmp_path / "o", "America/New_York")
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    first = datetime(2026, 11, 1, 5, 30, 0, 111111, tzinfo=timezone.utc)
    second = datetime(2026, 11, 1, 6, 30, 0, 111111, tzinfo=timezone.utc)
    for m in (first, second):
        clock.at(m)
        mem.record_open_thread("The same made-up question?", domain="made-up", session_id="s")
    a, b = _rows(mem.threads_dir / "made-up.jsonl")
    assert a["timestamp"] == "2026-11-01T01:30:00.111111-04:00"
    assert b["timestamp"] == "2026-11-01T01:30:00.111111-05:00"
    assert a["thread_id"] != b["thread_id"]


def test_handoff_file_name_keeps_the_machine_local_digits(zone, clock, tmp_path):
    engine = HandoffEngine(str(tmp_path / "s"))
    rec = engine.write(note="made-up", source_instance="made-up-seat", source_session_id="x")
    digits = WINTER.astimezone().replace(tzinfo=None).strftime("%Y%m%dT%H%M%S_%f")
    assert Path(rec["_path"]).name.startswith(digits + "_made-up-seat_")


def test_a_new_entry_has_a_claim_id_of_the_same_shape_and_is_found_by_it(zone, clock, tmp_path):
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    p = mem.record_insight(
        domain="made-up", content="find me", session_id="s1", return_claim_id=True
    )
    assert len(p.claim_id) == 64 and int(p.claim_id, 16) >= 0
    found, _path, _full = prov_mod.resolve_claim(p.claim_id, tmp_path / "s" / "chronicle")
    assert found["content"] == "find me"
    assert found["timestamp"] == _want(WINTER, zone)


def test_one_moment_in_two_spellings_gives_two_claim_ids_today_reported_not_changed():
    """derive_claim_id hashes the stamp TEXT; the same moment spelt in UTC and
    in local time gives two ids. Today's code treats them as different; this
    build does not change that; it is reported, not fixed."""
    utc = {"timestamp": "2026-12-03T00:30:55.469905+00:00", "domain": "d", "content": "c"}
    local = dict(utc, timestamp="2026-12-02T19:30:55.469905-05:00")
    assert instants.parse_stamp(utc["timestamp"]) == instants.parse_stamp(local["timestamp"])
    assert prov_mod.derive_claim_id(utc) != prov_mod.derive_claim_id(local)


def test_legacy_thread_id_backfill_differs_by_spelling_reported_not_changed(tmp_path):
    """A stored thread with NO thread_id gets one derived from the stored
    stamp's own wall clock (memory._parse_iso then strftime). One moment in
    two spellings derives two ids. Unchanged by this build; every thread
    written since thread ids exist carries its id, so no new row reaches this."""
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    rows = [
        {"question": "q", "timestamp": "2026-12-03T00:30:55+00:00", "domain": "a"},
        {"question": "q", "timestamp": "2026-12-02T19:30:55-05:00", "domain": "b"},
    ]
    for r in rows:
        with open(mem.threads_dir / f"{r['domain']}.jsonl", "a") as f:
            f.write(json.dumps(r) + "\n")
    ids = {t["domain"]: t["thread_id"] for t in mem.get_open_threads(limit=10)}
    assert ids["a"].startswith("thread_20261203_003055_")
    assert ids["b"].startswith("thread_20261202_193055_")


# ── (test 5) duplicates are still caught ────────────────────────────────────


def test_the_same_entry_written_twice_at_the_tip_is_caught(zone, clock, tmp_path):
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    mem.record_insight(domain="made-up", content="twice", session_id="s1")
    clock.at(WINTER + timedelta(seconds=2))
    again = mem.record_insight(domain="made-up", content="twice", session_id="s1")
    assert isinstance(again, DedupedInsightPath)
    assert len(_rows(Path(again))) == 1


@pytest.mark.parametrize("earlier", ["2026-12-03T00:30:54.000000+00:00", "2026-12-03T00:30:54Z"])
def test_a_retry_across_the_cutover_is_caught(zone, clock, tmp_path, earlier):
    """The earlier copy was written in UTC by the old code; the retry is
    stamped in local time. Same entry inside the window: one row."""
    mem = ExperientialMemory(root=str(tmp_path / "s" / "chronicle"))
    shard = mem.insights_dir / "made-up" / "s1.jsonl"
    shard.parent.mkdir(parents=True)
    old = {
        "timestamp": earlier,
        "domain": "made-up",
        "content": "retry",
        "intensity": 0.5,
        "layer": "hypothesis",
        "session_id": "s1",
    }
    shard.write_text(json.dumps(old) + "\n")
    again = mem.record_insight(domain="made-up", content="retry", session_id="s1")
    assert isinstance(again, DedupedInsightPath)
    assert shard.read_text() == json.dumps(old) + "\n"


# ── (test 4) an older root keeps every byte ─────────────────────────────────


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_a_root_written_by_the_base_code_keeps_every_byte(zone, clock, tmp_path):
    """tests/fixtures/localtime_base_root was written by the base code
    (c955054). After the tip's append-only writers and its readers run over a
    copy, every old file is byte-for-byte what it was, apart from rows
    appended at its end. Writers that rewrite a file whole by design
    (resolve_thread*, mark_consumed, metabolism) are not run here."""
    root = tmp_path / "copy"
    shutil.copytree(FIXTURE_ROOT, root)
    before = _snapshot(root)
    assert before, "the fixture root is empty: this test would prove nothing"

    mem = ExperientialMemory(root=str(root / "chronicle"))
    engine = HandoffEngine(str(root))
    registry = PolicyRegistry(root / "policies" / "policies.jsonl")
    tid = mem.get_open_threads(limit=5)[0]["thread_id"]
    old_handoff = next(p for p in (root / "handoffs").glob("2*.json"))
    # writers (append)
    mem.record_insight(
        domain="made-up,garden", content="a new made-up row", session_id="session_fixture_a"
    )
    mem.record_open_thread(
        "A new made-up question?", domain="made-up-garden", session_id="session_fixture_a"
    )
    mem.touch_thread(tid, "a new made-up touch", instance_id="tip-writer")
    mem.record_learning("new made-up", "new lesson", applies_to="made-up-garden", session_id="s")
    engine.write(note="a new made-up handoff", source_instance="tip-writer", source_session_id="s")
    engine.sign(str(old_handoff), "tip-reader")
    registry.set_policy(statement="Another made-up rule.", domain="made-up", set_by="fixture-owner")
    # readers
    mem.recall_insights(limit=50)
    mem.recall_insights(limit=50, order="oldest")
    mem.recall_insights(limit=50, start_date="2026-12-01", end_date="2026-12-04")
    mem.get_open_threads(limit=50)
    mem.get_thread_touches()
    mem.check_mistakes("")
    engine.all()
    engine.unsigned_by("tip-reader")
    registry.current_policies()
    registry.boot_line()

    after = _snapshot(root)
    for name, old in before.items():
        new = after[name]
        assert new[: len(old)] == old, f"{name}: an old byte changed"
        tail = new[len(old) :]
        if tail:
            assert name.endswith(".jsonl"), f"{name}: grew but is not an append-only log"
            assert all(json.loads(x) for x in tail.decode().splitlines()), name
