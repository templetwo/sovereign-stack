"""The guardian signal lifecycle (builder spec v2, 2026-11-15). tmp roots only.

Every scan passes ``provider=`` (to ``scan_guardian``) or ``guardian_provider=``
(to ``scan_all``). Under ``tmp_sovereign_root`` the root check in
``_guardian_payload`` MATCHES (``SOVEREIGN_ROOT`` is the tmp root), so a scan
with no provider would reach the live reader, whose 45 s process-global cache
can serve another test's stubbed payload. An unavailable probe is always
``lambda: None``, never ``provider=None``.

Streaks live only in the scan certificate (``guardian_observation``), so every
multi-sweep test runs each sweep through ``sl.scan_all`` (which reads and
writes the block) unless its docstring says otherwise.

New names (``gt.issue_key``, ``sl.guardian_native_id``, ...) are reached by
attribute inside each test, never imported at module level, so a missing name
fails only the test that uses it.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import pytest

from sovereign_stack import dashboard_readers as dr
from sovereign_stack import guardian_tools as gt
from sovereign_stack import signal_ledger as sl
from sovereign_stack.dispatch_context import reset_caller_seat, set_caller_seat

T0 = datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)
RAPPORTD = "listens on every interface: rapportd"
NOT_READ = "listeners not read: the probe returned nothing"
UNPARSED = "listener lines not understood by the parser"
ORIGIN_PATH = "guardian:dashboard_readers.read_guardian"


def _at(offset_seconds: float) -> str:
    """A probe timestamp in the scorer's own form (``isoformat``, +00:00)."""
    return (T0 + timedelta(seconds=offset_seconds)).isoformat()


def _ledger_form(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _measured(issues, ts, **over) -> dict:
    payload = {
        "issues": list(issues),
        "health_score": 90,
        "timestamp": ts,
        "listener_returncode": 0,
        "listener_control_seen": True,
    }
    payload.update(over)
    return payload


def _scan(root, payload) -> dict:
    """One sweep through scan_all, which carries the observation block."""
    return sl.scan_all(root, guardian_provider=lambda: payload)


def _guardian_rows(root) -> list[dict]:
    return [r for r in sl.load_latest(root).values() if r.get("source") == "guardian"]


def _by_concern(root, text) -> dict:
    hits = [r for r in _guardian_rows(root) if r.get("concern") == text]
    assert len(hits) == 1, f"expected one guardian row for {text!r}, found {len(hits)}"
    return hits[0]


def _observation(root) -> dict | None:
    marker = json.loads(sl.scan_marker_path(root).read_text(encoding="utf-8"))
    return marker.get("guardian_observation")


def _ledger_lines(root) -> list[dict]:
    text = sl.ledger_path(root).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _ack(root, sid, state, reason, seat="seat:tester") -> dict:
    token = set_caller_seat(seat)
    try:
        out = json.loads(
            sl.handle_signal_tool(
                "signal_ack", {"signal_id": sid, "state": state, "reason": reason}, root=root
            )
        )
    finally:
        reset_caller_seat(token)
    assert out.get("ok"), out
    return out


class _Clock:
    """A controlled ``sl._now`` so person closes and probe times share a clock."""

    def __init__(self, start: datetime) -> None:
        self.t = start

    def now(self) -> str:
        return _ledger_form(self.t)

    def set(self, offset_seconds: float) -> str:
        """Move to T0 + offset; return that moment in the scorer's form."""
        self.t = T0 + timedelta(seconds=offset_seconds)
        return self.t.isoformat()


@pytest.fixture
def clock(monkeypatch):
    c = _Clock(T0)
    monkeypatch.setattr(sl, "_now", c.now)
    return c


def _legacy_row(text, produced_at, *, state="open", closed_by=None, closed_at=None, reason=None):
    return sl._row(
        signal_id=sl.signal_id_for("guardian", text),
        source="guardian",
        produced_at=produced_at,
        owner="watch-2/3",
        state=state,
        reason=reason,
        closed_by=closed_by,
        closed_at=closed_at,
        updated_at=closed_at or produced_at,
        kind="issue",
        concern=text,
        origin=sl._origin("guardian", text, path=ORIGIN_PATH),
    )


# ── T1 / T2 ────────────────────────────────────────────────────────────────


def test_t1_t2_two_counted_absences_close_one_does_not(tmp_sovereign_root):
    """T1 + T2 (scan_all). Present at t0-600, absent at t0: still open (T2,
    GUARD). Absent again at t0+600: closed by the sweep, saying what it saw."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0)))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(600)))
    row = _by_concern(root, RAPPORTD)
    assert row["state"] == "acted"
    assert row["closed_by"] == "guardian-sweep"
    assert row["reason"].startswith("absent from 2 measured guardian probes")
    assert "cleared" not in row["reason"]


# ── T3 ─────────────────────────────────────────────────────────────────────


def test_t3_unmeasured_sweeps_hold_then_measured_close(tmp_sovereign_root):
    """T3 (scan_all). Three unmeasured sweeps, each changing one field: the
    not-read issue, health_score None, no timestamp. GUARD: stays open. Then
    two measured absences 600 s apart close it."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([NOT_READ], _at(0)))
    _scan(root, _measured([], _at(600), health_score=None))
    no_ts = _measured([], _at(1200))
    del no_ts["timestamp"]
    _scan(root, no_ts)
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(1800)))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(2400)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


# ── T4 ─────────────────────────────────────────────────────────────────────


def test_t4_unparsed_issue_is_not_counted(tmp_sovereign_root):
    """T4 (scan_all). A payload carrying UNPARSED_ISSUE with an int score is a
    partial read and is not counted. Then two clean measured absences close."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([UNPARSED], _at(0), health_score=80))
    _scan(root, _measured([], _at(600)))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(1200)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


# ── T5 ─────────────────────────────────────────────────────────────────────


def test_t5_spacing_rule_counts_by_probe_timestamp(tmp_sovereign_root):
    """T5 (scan_all). Absent at t0, t0 (same probe), t0+300, t0+900. Only t0
    and t0+900 are counted, so the row closes on the fourth absence."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    for offset in (0, 0, 300):
        _scan(root, _measured([], _at(offset)))
        assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(900)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


# ── T6 ─────────────────────────────────────────────────────────────────────


def test_t6_unavailable_holds_the_streak(tmp_sovereign_root):
    """T6 (scan_all). Absent, unavailable, absent: the unavailable sweep neither
    resets nor advances the streak, so the second absence closes."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0)))
    out = _scan(root, None)
    assert out["source_status"]["guardian"] == "unavailable"
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(600)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


# ── T7 ─────────────────────────────────────────────────────────────────────


def test_t7_presence_reopens_a_sweep_close(tmp_sovereign_root):
    """T7 (scan_all). After a sweep close, presence reopens the row, in the
    ledger's timestamp form, and the reopen counts as an open."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0)))
    _scan(root, _measured([], _at(600)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"
    out = _scan(root, _measured([RAPPORTD], _at(1200)))
    row = _by_concern(root, RAPPORTD)
    assert row["state"] == "open"
    assert row["reopened"]["prev_closed_by"] == "guardian-sweep"
    assert re.search(r"\.\d{3}Z$", row["produced_at"]), row["produced_at"]
    assert out["counts"]["guardian"] == 1


# ── T8 / T9 / T10: a person's closure ─────────────────────────────────────


def test_t8_person_ack_reopens_only_after_absence_and_return(tmp_sovereign_root, clock):
    """T8 (scan_all, clock). An acknowledgement stands while the condition
    continues. After two counted absences after the ack, a return reopens."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(0)))
    sid = _by_concern(root, RAPPORTD)["signal_id"]
    clock.set(60)
    _ack(root, sid, "acknowledged", "seen it")
    for offset in (660, 1260, 1860):
        _scan(root, _measured([RAPPORTD], clock.set(offset)))
        assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    _scan(root, _measured([], clock.set(2460)))
    _scan(root, _measured([], clock.set(3060)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    _scan(root, _measured([RAPPORTD], clock.set(3660)))
    assert sl.load_latest(root)[sid]["state"] == "open"


def test_t9_one_absence_is_not_a_recurrence(tmp_sovereign_root, clock):
    """T9 (scan_all, clock). GUARD: ack, one counted absence, then present:
    stays acknowledged and no absence record was written. (Spec: paired with
    T8, whose red half is the same rule.)"""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(0)))
    sid = _by_concern(root, RAPPORTD)["signal_id"]
    clock.set(60)
    _ack(root, sid, "acknowledged", "seen it")
    _scan(root, _measured([], clock.set(660)))
    _scan(root, _measured([RAPPORTD], clock.set(1260)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    assert not any("absent_after_close_at" in r for r in _ledger_lines(root))


def test_t10_dismissal_holds_and_re_ack_converts_without_reopening(tmp_sovereign_root, clock):
    """T10 (scan_all, clock). A dismissal is honoured through absence and
    return. Re-acking it as acknowledged while present converts it and leaves
    it closed. Then two absences and a return reopen it."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(0)))
    sid = _by_concern(root, RAPPORTD)["signal_id"]
    clock.set(60)
    _ack(root, sid, "dismissed", "expected on this box")
    _scan(root, _measured([], clock.set(660)))
    _scan(root, _measured([], clock.set(1260)))
    _scan(root, _measured([RAPPORTD], clock.set(1860)))
    assert sl.load_latest(root)[sid]["state"] == "dismissed"
    clock.set(1900)
    _ack(root, sid, "acknowledged", "changed my mind")
    _scan(root, _measured([RAPPORTD], clock.set(2460)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    _scan(root, _measured([], clock.set(3060)))
    _scan(root, _measured([], clock.set(3660)))
    _scan(root, _measured([RAPPORTD], clock.set(4260)))
    assert sl.load_latest(root)[sid]["state"] == "open"


# ── T11: identity ─────────────────────────────────────────────────────────


def test_t11_identity_is_the_condition_not_the_wording(tmp_sovereign_root):
    """T11 (scan_all). A different program on the same house-network port is
    one signal; the Ollama rule's text and an every-interface ollama are one."""
    root = tmp_sovereign_root
    _scan(root, _measured(["listens on the house network: port 8095 (python)"], _at(0)))
    _scan(root, _measured(["listens on the house network: port 8095 (node)"], _at(60)))
    assert len(_guardian_rows(root)) == 1
    _scan(root, _measured(["Ollama exposed on all interfaces"], _at(120)))
    _scan(root, _measured(["listens on every interface: Ollama"], _at(180)))
    assert len(_guardian_rows(root)) == 2


# ── T12 / T13 / T22: adoption ─────────────────────────────────────────────


def test_t12_open_legacy_rows_are_adopted_and_renamed(tmp_sovereign_root):
    """T12 (one scan_all). Two open legacy rows for one port: S is written
    open with the older age, then both are closed as renamed."""
    root = tmp_sovereign_root
    l1_text = "listens on the house network: port 8095 (python)"
    l2_text = "listens on the house network: port 8095 (node, python)"
    l1 = _legacy_row(l1_text, "2026-11-10T01:00:00.000Z")
    l2 = _legacy_row(l2_text, "2026-11-12T01:00:00.000Z")
    sl._append(l1, root)
    sl._append(l2, root)
    legacy = {l1["signal_id"], l2["signal_id"]}
    out = _scan(root, _measured([l2_text], _at(0)))
    others = [r for r in _guardian_rows(root) if r["signal_id"] not in legacy]
    assert len(others) == 1, "adoption must write exactly one v2 row"
    s = others[0]
    assert s["signal_id"] == sl.signal_id_for(
        "guardian", sl.guardian_native_id("house_network", "8095")
    )
    assert s["state"] == "open"
    assert s["produced_at"] == l1["produced_at"]
    assert s["adopted_from"] == sorted(legacy)
    latest = sl.load_latest(root)
    for sid in legacy:
        assert latest[sid]["state"] == "acted"
        assert latest[sid]["closed_by"] == "guardian-sweep"
        assert latest[sid]["reason"] == f"renamed: now tracked as {s['signal_id']}"
    lines = _ledger_lines(root)
    s_at = next(i for i, r in enumerate(lines) if r["signal_id"] == s["signal_id"])
    close_at = [
        i for i, r in enumerate(lines) if r["signal_id"] in legacy and r["state"] == "acted"
    ]
    assert len(close_at) == 2 and all(s_at < i for i in close_at)
    assert out["counts"]["guardian"] == 1


def test_t13_a_person_ack_of_the_old_wording_stands_on_the_new_id(tmp_sovereign_root):
    """T13 (scan_all). A legacy row acknowledged by seat:x: S is created in
    that state, and is not reopened while the condition continues."""
    root = tmp_sovereign_root
    sl._append(_legacy_row(RAPPORTD, "2026-11-10T01:00:00.000Z"), root)
    sl._append(
        _legacy_row(
            RAPPORTD,
            "2026-11-10T01:00:00.000Z",
            state="acknowledged",
            closed_by="seat:x",
            closed_at="2026-11-12T01:00:00.000Z",
            reason="acknowledged",
        ),
        root,
    )
    legacy = sl.signal_id_for("guardian", RAPPORTD)
    _scan(root, _measured([RAPPORTD], _at(0)))
    others = [r for r in _guardian_rows(root) if r["signal_id"] != legacy]
    assert len(others) == 1
    s = others[0]
    assert s["state"] == "acknowledged"
    assert s["closed_by"] == "seat:x"
    _scan(root, _measured([RAPPORTD], _at(600)))
    assert sl.load_latest(root)[s["signal_id"]]["state"] == "acknowledged"


def _seed_pair(root, l1_produced, l2_produced, l2_closed):
    l1_text = "listens on the house network: port 8095 (python)"
    l2_text = "listens on the house network: port 8095 (node, python)"
    l1 = _legacy_row(l1_text, l1_produced)
    l2_open = _legacy_row(l2_text, l2_produced)
    l2_closed_row = _legacy_row(
        l2_text,
        l2_produced,
        state="dismissed",
        closed_by="seat:x",
        closed_at=l2_closed,
        reason="not a concern",
    )
    for row in (l1, l2_open, l2_closed_row):
        sl._append(row, root)
    return l1, l2_closed_row, l2_text


def _the_new_row(root, legacy_ids) -> dict:
    others = [r for r in _guardian_rows(root) if r["signal_id"] not in legacy_ids]
    assert len(others) == 1, f"expected one adopted row, found {len(others)}"
    return others[0]


def test_t22a_latest_event_a_dismissal_wins(tmp_sovereign_root, clock):
    """T22 (a) (scan_all, clock). L1 open at 01:00, L2 dismissed at 09:00:
    S starts dismissed by seat:x; L1 is closed as renamed."""
    root = tmp_sovereign_root
    l1, l2, l2_text = _seed_pair(
        root, "2026-11-15T01:00:00.000Z", "2026-11-15T05:00:00.000Z", "2026-11-15T09:00:00.000Z"
    )
    _scan(root, _measured([l2_text], clock.set(0)))
    s = _the_new_row(root, {l1["signal_id"], l2["signal_id"]})
    assert s["state"] == "dismissed"
    assert s["closed_by"] == "seat:x"
    l1_now = sl.load_latest(root)[l1["signal_id"]]
    assert l1_now["state"] == "acted" and l1_now["reason"].startswith("renamed:")


def test_t22b_latest_event_an_open_wins(tmp_sovereign_root, clock):
    """T22 (b) (scan_all, clock). L2 dismissed at 05:00, L1 produced at 09:00:
    S starts open with L1's age."""
    root = tmp_sovereign_root
    l1, l2, l2_text = _seed_pair(
        root, "2026-11-15T09:00:00.000Z", "2026-11-15T01:00:00.000Z", "2026-11-15T05:00:00.000Z"
    )
    _scan(root, _measured([l2_text], clock.set(0)))
    s = _the_new_row(root, {l1["signal_id"], l2["signal_id"]})
    assert s["state"] == "open"
    assert s["produced_at"] == l1["produced_at"]


def test_t22c_a_tie_starts_open(tmp_sovereign_root, clock):
    """T22 (c) (scan_all, clock). L1's produced_at equals L2's closed_at: the
    reading that closes less, S starts open."""
    root = tmp_sovereign_root
    l1, l2, l2_text = _seed_pair(
        root, "2026-11-15T05:00:00.000Z", "2026-11-15T01:00:00.000Z", "2026-11-15T05:00:00.000Z"
    )
    _scan(root, _measured([l2_text], clock.set(0)))
    s = _the_new_row(root, {l1["signal_id"], l2["signal_id"]})
    assert s["state"] == "open"


# ── T14 ────────────────────────────────────────────────────────────────────


def test_t14_unmappable_open_row_closes_by_absence(tmp_sovereign_root):
    """T14 (scan_all). An open row in wording no current code produces closes
    after two counted measured absences."""
    root = tmp_sovereign_root
    text = "23 listening ports (elevated)"
    sl._append(_legacy_row(text, "2026-11-10T01:00:00.000Z"), root)
    _scan(root, _measured([], _at(0)))
    _scan(root, _measured([], _at(600)))
    row = sl.load_latest(root)[sl.signal_id_for("guardian", text)]
    assert row["state"] == "acted"
    assert row["reason"].startswith("absent from")


# ── T15: the probe outage ─────────────────────────────────────────────────


def test_t15_a_probe_outage_is_raised_then_closed(tmp_sovereign_root, clock):
    """T15 (scan_all, clock). Unavailable at t0, t0+1800, t0+3600: no outage
    row after the second, an open one after the third. Two counted measured
    probes then close it."""
    root = tmp_sovereign_root

    def outage_rows():
        return [r for r in _guardian_rows(root) if r.get("concern") == "guardian probe unavailable"]

    for offset in (0, 1800):
        clock.set(offset)
        out = _scan(root, None)
        assert out["source_status"]["guardian"] == "unavailable"
    assert outage_rows() == []
    clock.set(3600)
    out = _scan(root, None)
    assert out["source_status"]["guardian"] == "unavailable"
    rows = outage_rows()
    assert len(rows) == 1 and rows[0]["state"] == "open"
    _scan(root, _measured([], clock.set(4200)))
    _scan(root, _measured([], clock.set(4800)))
    assert outage_rows()[0]["state"] == "acted"


# ── T16: display ──────────────────────────────────────────────────────────


def test_t16_a_v2_native_id_carries_no_resource_and_is_withheld(tmp_sovereign_root):
    """T16 (scan_all, then signals_summary list mode)."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], datetime.now(timezone.utc).isoformat()))
    stored = _by_concern(root, RAPPORTD)
    assert stored["origin"]["native_id"].startswith("v2|")
    assert "rapportd" not in stored["origin"]["native_id"]
    out = json.loads(
        sl.handle_signal_tool("signals_summary", {"mode": "list", "source": "guardian"}, root=root)
    )
    assert out["ok"], out
    [listed] = out["signals"]
    assert listed["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
    assert "rapportd" not in json.dumps(out)
    assert out["withheld_origin_fields"] == 1


# ── T17: the marker block ─────────────────────────────────────────────────


def test_t17_marker_block_is_written_and_garbage_never_invalidates(tmp_sovereign_root):
    """T17 (scan_all). The block is written; garbage in it leaves the
    certificate valid and is replaced by a fresh default on the next scan."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(0)))
    block = _observation(root)
    assert block is not None and block["version"] == 1
    path = sl.scan_marker_path(root)
    marker = json.loads(path.read_text(encoding="utf-8"))
    marker["guardian_observation"] = {"version": "x", "streaks": 5, "present": "nope"}
    path.write_text(json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8")
    assert sl.heartbeat_field(root)["measured"] is True
    decision, _err = sl._refresh_decision(root)
    assert decision != "refuse"
    # A present probe, so this sweep adds no streak of its own: what is left is
    # the default the garbage was replaced by, plus this probe's facts.
    _scan(root, _measured([RAPPORTD], _at(600)))
    fresh = _observation(root)
    assert fresh["version"] == 1
    assert fresh["streaks"] == {}
    assert fresh["consecutive_unavailable"] == 0
    assert fresh["last_counted_probe_at"] == "2026-11-15T12:10:00.000Z"


# ── T18: the guarded append ───────────────────────────────────────────────


def test_t18_guarded_append(tmp_sovereign_root):
    """T18. On 25e796f this is a missing-name red: the function does not exist."""
    root = tmp_sovereign_root
    text = "23 listening ports (elevated)"
    seeded = _legacy_row(text, "2026-11-10T01:00:00.000Z")
    del seeded["updated_at"]
    sl._append(seeded, root)
    sid = seeded["signal_id"]
    expected = sl.load_latest(root)[sid]
    # (c) whole-row equality with a row that has no updated_at.
    new_row = dict(expected, updated_at="2026-11-11T00:00:00.000Z")
    assert sl._guardian_guarded_append(sid, new_row, root, expected=expected, expect_absent=False)
    # (a) a person's ack lands between the decision and the write.
    decided_on = sl.load_latest(root)[sid]
    _ack(root, sid, "acknowledged", "seen")
    size = sl.ledger_path(root).stat().st_size
    assert not sl._guardian_guarded_append(
        sid, dict(decided_on, state="open"), root, expected=decided_on, expect_absent=False
    )
    assert sl.ledger_path(root).stat().st_size == size
    # (b) expect_absent when a row exists.
    assert not sl._guardian_guarded_append(sid, decided_on, root, expected=None, expect_absent=True)
    # (d) programming error.
    with pytest.raises(ValueError):
        sl._guardian_guarded_append(sid, decided_on, root, expected=None, expect_absent=False)


# ── T19: issue_key against the scorer ─────────────────────────────────────


def test_t19_issue_key_round_trips_every_scorer_shape(tmp_path, monkeypatch):
    """T19. Missing-name red on 25e796f."""
    expected = {"status": "found", "every_interface_commands": [], "lan_ports": []}
    fixtures = [
        ["ollama 100 t 3u IPv4 0x1 0t0 TCP *:11434 (LISTEN)"],
        ["ollama 100 t 3u IPv6 0x1 0t0 TCP [::]:11434 (LISTEN)"],
        ["rapportd 686 t 11u IPv4 0xa 0t0 TCP *:49350 (LISTEN)"],
        ["beszel 9 t 3u IPv4 0xc 0t0 TCP 192.168.1.191:8090 (LISTEN)"],
        [
            "Python 7 t 4u IPv4 0xd 0t0 TCP 127.0.0.1:3435 (LISTEN)",
            "this line is not an lsof line",
        ],
        [],
    ]
    seen_texts = []
    for lines in fixtures:
        status = gt._evaluate_status(lines, {}, expected)
        for issue in status["issues"]:
            if issue == "No issues detected":
                continue
            seen_texts.append(issue)
            assert gt.issue_key(issue) is not None, issue
    assert "Ollama exposed on all interfaces" in seen_texts
    assert "listens on every interface: ollama" in seen_texts
    assert UNPARSED in seen_texts and NOT_READ in seen_texts
    assert gt.issue_key("Ollama exposed on all interfaces") == gt.issue_key(
        "listens on every interface: ollama"
    )
    assert gt.issue_key(gt.issue_every_interface("rapportd")) == ("every_interface", "rapportd")
    built = gt.issue_house_network(8095, ["python", "node"])
    assert built == "listens on the house network: port 8095 (node, python)"
    assert gt.issue_key(built) == ("house_network", "8095")
    assert gt.OLLAMA_EVERY_INTERFACE_ISSUE == "Ollama exposed on all interfaces"
    assert gt.issue_key("23 listening ports (elevated)") is None
    native = sl.guardian_native_id("every_interface", "rapportd")
    assert re.fullmatch(r"v2\|every_interface\|[0-9a-f]{12}", native), native


# ── T20 ────────────────────────────────────────────────────────────────────


def test_t20_guardian_sweep_is_a_reserved_seat_name():
    from sovereign_stack import sse_server

    assert "guardian-sweep" in sse_server.reserved_seat_names()


# ── T21: list observation ─────────────────────────────────────────────────


def test_t21_listed_guardian_rows_carry_the_observation(tmp_sovereign_root):
    """T21 (scan_all, then list_signals). A halt row gets no observation key."""
    root = tmp_sovereign_root
    (root / "daemons" / "halts").mkdir(parents=True, exist_ok=True)
    (root / "daemons" / "halts" / "20261115T120000.md").write_text("halt\n", encoding="utf-8")
    _scan(root, _measured([RAPPORTD], datetime.now(timezone.utc).isoformat()))
    rows = sl.list_signals(root, state="open")
    guardian = [r for r in rows if r["source"] == "guardian"]
    halts = [r for r in rows if r["source"] == "halt"]
    assert len(guardian) == 1 and len(halts) == 1
    obs = guardian[0]["observation"]
    assert obs["state"] == "present"
    assert isinstance(obs["measured_age_seconds"], int)
    assert "observation" not in halts[0]


# ── T23 / T24 / T25 / T26: what is not a measured probe ───────────────────


def test_t23_missing_or_none_issues_is_unavailable(tmp_sovereign_root):
    """T23 (scan_all). A payload with no issue list said nothing about issues."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    missing = _measured([], _at(0))
    del missing["issues"]
    out = _scan(root, missing)
    assert out["source_status"]["guardian"] == "unavailable:issues missing"
    out = _scan(root, _measured([], _at(600)) | {"issues": None})
    assert out["source_status"]["guardian"] == "unavailable:issues missing"
    _scan(root, _measured([], _at(1200)))
    assert _by_concern(root, RAPPORTD)["state"] == "open"


def test_t23_consecutive_unavailable_advances(tmp_sovereign_root):
    """T23, second half (scan_all): the outage counter advances on both."""
    root = tmp_sovereign_root
    missing = _measured([], _at(0))
    del missing["issues"]
    _scan(root, missing)
    _scan(root, _measured([], _at(600)) | {"issues": None})
    assert _observation(root)["consecutive_unavailable"] == 2


def test_t24_a_skipped_entry_makes_the_probe_unmeasured(tmp_sovereign_root):
    """T24 (scan_all). GUARD: an entry the scan could not identify makes the
    read unmeasured, so the open row is not closed. (Spec: GUARD only.)"""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    for offset in (0, 600):
        out = _scan(root, _measured(["listens on every interface: sshd", ["x"]], _at(offset)))
        assert out["source_status"]["guardian"] == "degraded:1 unusable ids"
    assert _by_concern(root, RAPPORTD)["state"] == "open"


def test_t25_non_zero_return_code_is_unmeasured(tmp_sovereign_root):
    """T25 (scan_all). Return code 1 holds; return code 0 then closes."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0), listener_returncode=1))
    _scan(root, _measured([], _at(600), listener_returncode=1))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(1200)))
    _scan(root, _measured([], _at(1800)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


def test_t26_missing_control_is_unmeasured(tmp_sovereign_root):
    """T26 (scan_all). Control not seen, then both new fields omitted: holds
    through all four. Then two measured absences close."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0), listener_control_seen=False))
    _scan(root, _measured([], _at(600), listener_control_seen=False))
    for offset in (1200, 1800):
        bare = _measured([], _at(offset))
        del bare["listener_returncode"]
        del bare["listener_control_seen"]
        _scan(root, bare)
        assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(2400)))
    _scan(root, _measured([], _at(3000)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"


# ── T27 ────────────────────────────────────────────────────────────────────


def test_t27_unmappable_person_close_never_gets_an_absence_copy(tmp_sovereign_root):
    """T27 (scan_all). GUARD: an acknowledged unmappable row gets no row at
    all from three measured counted sweeps. (Spec: GUARD only.)"""
    root = tmp_sovereign_root
    text = "23 listening ports (elevated)"
    sl._append(_legacy_row(text, "2026-11-10T01:00:00.000Z"), root)
    sl._append(
        _legacy_row(
            text,
            "2026-11-10T01:00:00.000Z",
            state="acknowledged",
            closed_by="seat:x",
            closed_at="2026-11-12T01:00:00.000Z",
            reason="acknowledged",
        ),
        root,
    )
    before = sl.ledger_path(root).stat().st_size
    for offset in (0, 600, 1200):
        _scan(root, _measured([], _at(offset)))
    assert sl.ledger_path(root).stat().st_size == before
    assert not any("absent_after_close_at" in r for r in _ledger_lines(root))


# ── T28: the reader's two new facts ───────────────────────────────────────


def test_t28_reader_publishes_return_code_and_control(monkeypatch):
    """T28. Stubs ``dr._guardian_probe``; the real reader runs."""
    services = {"ollama": False, "sovereign": True}
    own = f"Python {os.getpid()} t 4u IPv4 0xd 0t0 TCP 127.0.0.1:3434 (LISTEN)"
    other = "rapportd 686 t 11u IPv4 0xa 0t0 TCP 127.0.0.1:49350 (LISTEN)"

    def read(probe_result):
        monkeypatch.setattr(dr, "_guardian_probe", lambda: probe_result)
        dr.reset_caches()
        try:
            return dr.read_guardian()
        finally:
            dr.reset_caches()

    got = read(([own, other], services, 0))
    assert got["listener_returncode"] == 0
    assert got["listener_control_seen"] is True
    got = read(([other], services, 0))
    assert got["listener_control_seen"] is False
    got = read(([own, other], services))
    assert got["listener_returncode"] is None


# ── T29: the deadline ─────────────────────────────────────────────────────


def test_t29_scan_guardian_respects_its_deadline(tmp_sovereign_root):
    """T29 (scan_all for setup, then scan_guardian directly with
    prev_observation). A deadline already past stops the walk before any
    write and leaves every streak as it was."""
    root = tmp_sovereign_root
    a = "listens on every interface: rapportd"
    b = "listens on every interface: sshd"
    _scan(root, _measured([a, b], _at(-600)))
    _scan(root, _measured([], _at(0)))
    prev = _observation(root)
    size = sl.ledger_path(root).stat().st_size
    result = sl.scan_guardian(
        root,
        provider=lambda: _measured([], _at(600)),
        deadline=time.monotonic() - 1,
        prev_observation=prev,
    )
    assert sl.ledger_path(root).stat().st_size == size
    assert result.unreached == ["guardian:lifecycle"]
    assert result.observation["streaks"] == prev["streaks"]
    assert len(prev["streaks"]) == 2


# ══ FIX PASS (2026-11-15, HQ's decisions on the build review) ═══════════════
#
# F1/F2/F3 are the review's findings 1, 3 and 4, red on 72aa313. The M-tests
# close the review's "code changes no test caught" table: each pins existing
# behaviour, so it is green on 72aa313, and its red is the named code change.

PORT_PY = "listens on the house network: port 8095 (python)"
PORT_NODE = "listens on the house network: port 8095 (node, python)"


def _sid_v2(text) -> str:
    return sl.signal_id_for("guardian", sl.guardian_native_id(*gt.issue_key(text)))


def _raw_append(root, row) -> None:
    """Another process's bytes: written straight to the ledger file."""
    with sl.ledger_path(root).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def _cutting_budget(monkeypatch, cut_on_calls) -> None:
    """``_budget_exceeded`` True exactly on the listed 1-based calls made with a
    deadline; never True for ``deadline=None``."""
    calls = {"n": 0}

    def fake(deadline):
        if deadline is None:
            return False
        calls["n"] += 1
        return calls["n"] in cut_on_calls

    monkeypatch.setattr(sl, "_budget_exceeded", fake)


def _no_budget(monkeypatch) -> None:
    monkeypatch.setattr(sl, "_budget_exceeded", lambda deadline: False)


def _scan_direct(root, payload, prev_obs, deadline=None):
    """One sweep straight through scan_guardian, carrying the block by hand."""
    return sl.scan_guardian(
        root, provider=lambda: payload, deadline=deadline, prev_observation=prev_obs
    )


# ── F1: a cut never lets a PRESENT row keep its absence streak ─────────────


def test_f1a_cut_walk_present_row_drops_its_absence_streak(tmp_sovereign_root, clock, monkeypatch):
    """Review A4. Absent (count 1); present, but the walk is cut before the
    row; absent. Two absences that were not consecutive must not close it."""
    root = tmp_sovereign_root
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(-600)), None)
    sid = _sid_v2(RAPPORTD)
    r = _scan_direct(root, _measured([], clock.set(0)), r.observation)
    assert r.observation["streaks"][sid]["count"] == 1
    _cutting_budget(monkeypatch, {1})  # no legacy groups: call 1 is the walk's first row
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(600)), r.observation, deadline=1.0)
    assert r.unreached == ["guardian:lifecycle"]
    assert sid not in r.observation["streaks"]
    _no_budget(monkeypatch)
    _scan_direct(root, _measured([], clock.set(1200)), r.observation)
    assert sl.load_latest(root)[sid]["state"] == "open"


def test_f1b_cut_walk_cannot_undo_a_persons_ack(tmp_sovereign_root, clock, monkeypatch):
    """Review A4b. Ack; absent; present but cut; absent; present. The
    condition never had two consecutive absences, so the ack stands."""
    root = tmp_sovereign_root
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(-600)), None)
    sid = _sid_v2(RAPPORTD)
    clock.set(-300)
    _ack(root, sid, "acknowledged", "known")
    r = _scan_direct(root, _measured([], clock.set(0)), r.observation)
    _cutting_budget(monkeypatch, {1})
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(600)), r.observation, deadline=1.0)
    assert r.unreached == ["guardian:lifecycle"]
    _no_budget(monkeypatch)
    r = _scan_direct(root, _measured([], clock.set(1200)), r.observation)
    _scan_direct(root, _measured([RAPPORTD], clock.set(1800)), r.observation)
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    assert not any("absent_after_close_at" in row for row in _ledger_lines(root))


def test_f1c_adoption_cut_present_row_drops_its_absence_streak(
    tmp_sovereign_root, clock, monkeypatch
):
    """Review A4c (builder departure 9's half). A cut inside adoption skips the
    walk; a row the probe shows present still loses its absence streak."""
    root = tmp_sovereign_root
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(-600)), None)
    sid = _sid_v2(RAPPORTD)
    r = _scan_direct(root, _measured([], clock.set(0)), r.observation)
    _raw_append(root, _legacy_row(PORT_PY, _ledger_form(T0 - timedelta(hours=1))))
    _cutting_budget(monkeypatch, {1})  # call 1 is the first adoption group
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(600)), r.observation, deadline=1.0)
    assert r.unreached == ["guardian:lifecycle"]
    assert sid not in r.observation["streaks"]
    _no_budget(monkeypatch)
    _scan_direct(root, _measured([], clock.set(1200)), r.observation)
    assert sl.load_latest(root)[sid]["state"] == "open"


# ── F2: a legacy row with no recoverable text is outside rule 1 ────────────


def _textless_row(concern):
    row = _legacy_row(RAPPORTD, _ledger_form(T0 - timedelta(hours=2)))
    row.pop("origin")
    row["concern"] = concern
    return row


# A blank concern is no more recoverable than a missing one.
TEXTLESS = [None, "", "   "]


@pytest.mark.parametrize("concern", TEXTLESS)
def test_f2a_textless_row_is_not_closed_while_present(tmp_sovereign_root, clock, concern):
    """Review A11. Its id is a text id; the present set holds v2 ids, so the
    sweep could only ever read it as absent."""
    root = tmp_sovereign_root
    row = _textless_row(concern)
    _raw_append(root, row)
    for offset in (0, 600, 1200):
        _scan(root, _measured([RAPPORTD], clock.set(offset)))
    got = sl.load_latest(root)[row["signal_id"]]
    assert got["state"] == "open", got.get("reason")


@pytest.mark.parametrize("concern", TEXTLESS)
def test_f2b_textless_row_is_not_closed_while_absent(tmp_sovereign_root, clock, concern):
    """The other half: the sweep never closes it, on any evidence."""
    root = tmp_sovereign_root
    row = _textless_row(concern)
    _raw_append(root, row)
    for offset in (0, 600, 1200):
        _scan(root, _measured([], clock.set(offset)))
    assert sl.load_latest(root)[row["signal_id"]]["state"] == "open"


# ── F3: adoption never copies a close the sweep made ───────────────────────


@pytest.mark.parametrize("closer", ["guardian-sweep", "watch-2/3"])
def test_f3a_group_newest_event_a_sweep_close_is_skipped(tmp_sovereign_root, clock, closer):
    """Review A8. L1 open; L2 closed as renamed by the sweep, newest. S is
    missing and the condition is absent: S starts open from L1. "Made by the
    sweep" is every source-derived closer, the walk's own test of "not a
    person"."""
    root = tmp_sovereign_root
    l1 = _legacy_row(PORT_PY, _ledger_form(T0 - timedelta(hours=9)))
    l2_open = _legacy_row(PORT_NODE, _ledger_form(T0 - timedelta(hours=8)))
    l2 = dict(
        l2_open,
        state="acted",
        reason="renamed: now tracked as deadbeef",
        closed_by=closer,
        closed_at=_ledger_form(T0 - timedelta(hours=1)),
        updated_at=_ledger_form(T0 - timedelta(hours=1)),
    )
    for row in (l1, l2_open, l2):
        _raw_append(root, row)
    _scan(root, _measured([], clock.set(0)))
    s = sl.load_latest(root)[_sid_v2(PORT_PY)]
    assert s["state"] == "open", (s["state"], s.get("closed_by"), s.get("reason"))
    assert s["produced_at"] == l1["produced_at"]
    assert s["adopted_from"] == sorted([l1["signal_id"], l2["signal_id"]])


def test_f3b_group_of_only_sweep_closes_writes_no_stale_row(tmp_sovereign_root, clock):
    """Nothing in the group is a person's act or an open condition, so there is
    nothing to copy: no S while absent, and S opens fresh on presence."""
    root = tmp_sovereign_root
    for text, hours in ((PORT_PY, 9), (PORT_NODE, 8)):
        opened = _legacy_row(text, _ledger_form(T0 - timedelta(hours=hours)))
        _raw_append(root, opened)
        _raw_append(
            root,
            dict(
                opened,
                state="acted",
                reason="renamed: now tracked as deadbeef",
                closed_by="guardian-sweep",
                closed_at=_ledger_form(T0 - timedelta(hours=1)),
                updated_at=_ledger_form(T0 - timedelta(hours=1)),
            ),
        )
    sid = _sid_v2(PORT_PY)
    _scan(root, _measured([], clock.set(0)))
    assert sl.load_latest(root).get(sid) is None
    out = _scan(root, _measured([PORT_PY], clock.set(600)))
    s = sl.load_latest(root)[sid]
    assert s["state"] == "open"
    assert s["reason"] is None
    assert out["counts"]["guardian"] == 1


def test_f3c_untimed_fallback_skips_a_sweep_close():
    """The no-parseable-time fallback picks only among a person's closes.
    Unreachable through the ledger (validation requires the times), so the
    helper is called directly."""
    person = {
        "signal_id": "g-aaa",
        "state": "dismissed",
        "closed_by": "seat:x",
        "closed_at": "not a time",
        "reason": "fine",
        "produced_at": "not a time",
    }
    sweep = dict(
        person,
        signal_id="g-zzz",
        state="acted",
        closed_by="guardian-sweep",
        reason="renamed: now tracked as deadbeef",
    )
    native = sl.guardian_native_id("house_network", "8095")
    sid = sl.signal_id_for("guardian", native)
    row = sl._guardian_adopted_row(sid, native, [person, sweep])
    assert row["state"] == "dismissed" and row["closed_by"] == "seat:x"
    assert sl._guardian_adopted_row(sid, native, [sweep]) is None


# ── The review's surviving code changes, one test each ─────────────────────


def test_m8_a_probe_at_the_ack_instant_is_not_an_absence_after_it(tmp_sovereign_root, clock):
    """M8 (review A10c). A probe stamped exactly at the ack's closed_at is not
    after the ack, so it is not counted toward a recurrence."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(-600)))
    sid = _sid_v2(RAPPORTD)
    clock.set(0)
    _ack(root, sid, "acknowledged", "seen")
    _scan(root, _measured([], T0.isoformat()))
    _scan(root, _measured([], clock.set(600)))
    _scan(root, _measured([RAPPORTD], clock.set(1200)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"


def test_m9a_a_re_ack_restarts_the_absence_count(tmp_sovereign_root, clock):
    """M9. Ack; one counted absence; re-ack; one counted absence; present. The
    count restarts at the newer close, so there is no recurrence."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(-600)))
    sid = _sid_v2(RAPPORTD)
    clock.set(-300)
    _ack(root, sid, "acknowledged", "first look")
    _scan(root, _measured([], clock.set(0)))
    clock.set(300)
    _ack(root, sid, "acknowledged", "looked again")
    _scan(root, _measured([], clock.set(600)))
    _scan(root, _measured([RAPPORTD], clock.set(1200)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    assert not any("absent_after_close_at" in row for row in _ledger_lines(root))


def test_m9b_an_open_rows_streak_does_not_carry_into_a_persons_close(tmp_sovereign_root, clock):
    """M9, second shape. One counted absence while open; a person acks; one
    counted absence after the ack. Not two absences after the close."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(-600)))
    sid = _sid_v2(RAPPORTD)
    _scan(root, _measured([], clock.set(0)))
    clock.set(300)
    _ack(root, sid, "acknowledged", "seen")
    _scan(root, _measured([], clock.set(600)))
    _scan(root, _measured([RAPPORTD], clock.set(1200)))
    assert sl.load_latest(root)[sid]["state"] == "acknowledged"
    assert not any("absent_after_close_at" in row for row in _ledger_lines(root))


def test_m11_adoption_cut_does_not_open_beside_a_dismissal(tmp_sovereign_root, clock, monkeypatch):
    """M11 (review A5). Group A is adopted, group B is cut. S for B is not
    opened fresh by step 5, and the next sweep carries B's dismissal."""
    root = tmp_sovereign_root
    a = _legacy_row(RAPPORTD, _ledger_form(T0 - timedelta(hours=5)))
    b_open = _legacy_row(PORT_PY, _ledger_form(T0 - timedelta(hours=5)))
    b_closed = dict(
        b_open,
        state="dismissed",
        reason="known",
        closed_by="seat:x",
        closed_at=_ledger_form(T0 - timedelta(hours=4)),
        updated_at=_ledger_form(T0 - timedelta(hours=4)),
    )
    for row in (a, b_open, b_closed):
        _raw_append(root, row)
    _cutting_budget(monkeypatch, {2})
    r = _scan_direct(root, _measured([RAPPORTD, PORT_PY], clock.set(0)), None, deadline=1.0)
    assert r.unreached == ["guardian:lifecycle"]
    sb = _sid_v2(PORT_PY)
    assert sl.load_latest(root).get(sb) is None
    _no_budget(monkeypatch)
    _scan_direct(root, _measured([RAPPORTD, PORT_PY], clock.set(600)), r.observation)
    assert sl.load_latest(root)[sb]["state"] == "dismissed"


def test_m12_new_row_fields_are_type_checked(tmp_sovereign_root):
    """M12. The three lifecycle fields are validated when present."""
    base = _legacy_row(RAPPORTD, "2026-11-10T01:00:00.000Z")
    assert sl._validate_row(base) is None
    assert sl._validate_row(dict(base, adopted_from=["g-1"])) is None
    for bad in (
        {"adopted_from": "g-1"},
        {"adopted_from": ["g-1", ""]},
        {"absent_after_close_at": 5},
        {"reopened": "yes"},
        {"reopened": {"prev_state": 1}},
    ):
        assert sl._validate_row(dict(base, **bad)) is not None, bad


def test_m13_listing_reads_absent_only_with_no_outage_running(tmp_sovereign_root):
    """M13. A block whose last probe was measured but which counts an outage
    is not evidence of absence: the listed row reads unknown. The code never
    writes that pair; the clause is the reader not trusting that."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], datetime.now(timezone.utc).isoformat()))
    path = sl.scan_marker_path(root)
    marker = json.loads(path.read_text(encoding="utf-8"))
    block = marker["guardian_observation"]
    block.update(present=[], last_probe_class="measured", consecutive_unavailable=0)
    path.write_text(json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8")
    [row] = [r for r in sl.list_signals(root, state="open") if r["source"] == "guardian"]
    assert row["observation"]["state"] == "absent"
    block["consecutive_unavailable"] = 1
    path.write_text(json.dumps(marker, sort_keys=True) + "\n", encoding="utf-8")
    [row] = [r for r in sl.list_signals(root, state="open") if r["source"] == "guardian"]
    assert row["observation"]["state"] == "unknown"


@pytest.mark.parametrize("rc", [False, True])
def test_m14_a_bool_return_code_is_unmeasured(tmp_sovereign_root, clock, rc):
    """M14 (review A1b). ``False == 0`` in Python; a bool is not lsof's code."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(-600)))
    for k in range(3):
        _scan(root, _measured([], clock.set(600 * k), listener_returncode=rc))
    assert _by_concern(root, RAPPORTD)["state"] == "open"


def test_m22_a_v2_row_that_lost_its_origin_is_outside_the_walk(tmp_sovereign_root, clock):
    """M22, builder departure 3. A v2 row with no origin but a readable concern
    looks like a mappable legacy row whose adopted id is itself: outside
    adoption and outside the walk, so absence never closes it. (No writer
    drops origin today; this pins the reviewed behaviour.)"""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(-600)))
    sid = _sid_v2(RAPPORTD)
    stripped = dict(sl.load_latest(root)[sid], origin=None)
    _raw_append(root, stripped)
    for offset in (0, 600, 1200):
        _scan(root, _measured([], clock.set(offset)))
    assert sl.load_latest(root)[sid]["state"] == "open"


def test_m23_a_cut_counted_probe_still_uses_the_spacing_window(
    tmp_sovereign_root, clock, monkeypatch
):
    """M23. A counted probe whose walk was cut still moves
    last_counted_probe_at, so a probe 300 s later is not counted."""
    root = tmp_sovereign_root
    r = _scan_direct(root, _measured([RAPPORTD], clock.set(-600)), None)
    sid = _sid_v2(RAPPORTD)
    r = _scan_direct(root, _measured([], clock.set(0)), r.observation)
    _cutting_budget(monkeypatch, {1})
    r = _scan_direct(root, _measured([], clock.set(600)), r.observation, deadline=1.0)
    assert r.observation["last_counted_probe_at"] == _ledger_form(T0 + timedelta(seconds=600))
    _no_budget(monkeypatch)
    r = _scan_direct(root, _measured([], clock.set(900)), r.observation)
    assert sl.load_latest(root)[sid]["state"] == "open"
    _scan_direct(root, _measured([], clock.set(1200)), r.observation)
    assert sl.load_latest(root)[sid]["state"] == "acted"


def test_m30_presence_on_an_unmeasured_probe_reopens_a_sweep_close(tmp_sovereign_root):
    """M30. A sweep close is an inference; presence from any class reopens it."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0)))
    _scan(root, _measured([], _at(600)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"
    out = _scan(root, _measured([RAPPORTD], _at(1200), listener_control_seen=False))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    assert out["counts"]["guardian"] == 1


def test_m31_a_person_close_reopen_counts_as_an_open(tmp_sovereign_root, clock):
    """M31. The rule-2 reopen (absence record, then return) is counted."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], clock.set(0)))
    sid = _sid_v2(RAPPORTD)
    clock.set(60)
    _ack(root, sid, "acknowledged", "seen it")
    _scan(root, _measured([], clock.set(660)))
    _scan(root, _measured([], clock.set(1260)))
    out = _scan(root, _measured([RAPPORTD], clock.set(1860)))
    assert sl.load_latest(root)[sid]["state"] == "open"
    assert out["counts"]["guardian"] == 1


def test_m32_presence_on_an_uncounted_probe_resets_the_streak(tmp_sovereign_root):
    """M32. Absent (counted); present inside the spacing window (measured, not
    counted); absent (counted). Not two consecutive absences: stays open."""
    root = tmp_sovereign_root
    _scan(root, _measured([RAPPORTD], _at(-600)))
    _scan(root, _measured([], _at(0)))
    _scan(root, _measured([RAPPORTD], _at(300)))
    _scan(root, _measured([], _at(600)))
    assert _by_concern(root, RAPPORTD)["state"] == "open"
    _scan(root, _measured([], _at(1200)))
    assert _by_concern(root, RAPPORTD)["state"] == "acted"
