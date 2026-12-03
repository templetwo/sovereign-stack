"""The halt notes number (lane 2026-11-14_console-halts-guardian-24h, fix 1).

Measured that night: ``<root>/daemons/halts`` held three notes for two daemons
Anthony retired on 2026-09-29 and 09-30. The signal ledger held all three as
closed, 0 open. The console's HALT NOTES tile counted files, so it read 3, hot,
forever.

The contract these tests pin:
  * ``halts_count`` keeps meaning files on disk, so no outside reader breaks
    (``~/.claude/skills/hq-boot/scripts/boot_checks.sh`` prints it).
  * ``halts_open`` is the hot number, taken from the signal-ledger reading the
    snapshot already carries (``unacked_signals.by_source.halt``).
  * FAIL CLOSED: a missing, partial, stale or errored ledger reading is never
    0. It is None, ``halts_open_source`` says why, and the page and the TUI
    fall back to showing the file count hot, as before.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sovereign_stack import connectivity as conn
from sovereign_stack import dashboard as dash
from sovereign_stack import dashboard_readers as readers
from sovereign_stack import dashboard_web as web

STATIC_DIR = Path(web.__file__).parent / "dashboard_web_static"


def _ok_field(halt=0, **over):
    field = {
        "error": None,
        "ingestion": "ok",
        "scanned_at": "2026-11-14T07:17:42.229Z",
        "partial": False,
        "measured": True,
        "by_source": {"honk": 0, "halt": halt, "guardian": 1},
        "source_status": {"honk": "ok", "halt": "ok", "guardian": "ok"},
    }
    field.update(over)
    return field


# ── the pure reading ─────────────────────────────────────────────────────────


class TestHaltsOpenReading:
    def test_ok_reading_gives_the_ledger_number(self):
        n, src = dash.halts_open_reading(_ok_field(halt=0))
        assert n == 0
        assert "signal ledger" in src and "2026-11-14T07:17:42" in src

    def test_ok_reading_with_open_halts(self):
        n, _ = dash.halts_open_reading(_ok_field(halt=2))
        assert n == 2

    def test_another_source_unmeasured_still_counts_halts(self):
        field = _ok_field(
            halt=1,
            ingestion="degraded",
            error="unmeasured_sources:guardian",
            source_status={"honk": "ok", "halt": "ok", "guardian": "unavailable"},
        )
        field["by_source"]["guardian"] = None
        n, _ = dash.halts_open_reading(field)
        assert n == 1

    @pytest.mark.parametrize(
        "field",
        [
            None,
            "not a dict",
            {},
            # the blind shape signal_ledger._blind_field returns
            {
                "error": "not_scanned",
                "ingestion": "never",
                "measured": False,
                "by_source": None,
                "source_status": None,
            },
            _ok_field(ingestion="error", error="ledger_shrank:x"),
            _ok_field(ingestion="config_error", error="bad config"),
            _ok_field(ingestion="partial", partial=True, error="partial_scan:halt"),
            _ok_field(ingestion="refreshing", error="scan_stale:last scan 9999s ago"),
            _ok_field(source_status={"halt": "unavailable"}),
            _ok_field(by_source={"halt": None}),
            _ok_field(by_source={"halt": True}),
            _ok_field(by_source={"halt": -1}),
            _ok_field(by_source={"honk": 0}),
        ],
    )
    def test_anything_but_a_clean_reading_is_none_never_zero(self, field):
        n, src = dash.halts_open_reading(field)
        assert n is None
        assert src.startswith("not measured")


# ── collect_state / build_snapshot ───────────────────────────────────────────


def _three_notes(root: Path) -> None:
    """Three notes dated an hour BEFORE the fixture's scan (07:17:42Z), as the
    retired-daemon notes on the live box are. Since HQ review F3 a note newer
    than the scan makes the open count not measured, so a note stamped "now"
    would test that rule instead of the one each caller means to test."""
    import os

    halts = root / "daemons" / "halts"
    halts.mkdir(parents=True)
    for name in ("a.md", "b.md", "c.md"):
        (halts / name).write_text("halt")
        os.utime(halts / name, (1794640662.229 - 3600, 1794640662.229 - 3600))


def _three_ids() -> frozenset:
    """The ledger rows `_three_notes` needs to count (review round 4, R1): a
    note on disk without a row is not measured, so a test that expects the
    ledger number must say the ledger holds the notes."""
    from sovereign_stack import signal_ledger as sl

    return frozenset(sl.signal_id_for_native("halt", n) for n in ("a.md", "b.md", "c.md"))


def _ok_check():
    return [
        conn.EndpointStatus(name="sse", label="x", kind=conn.KIND_ALWAYS_ON, status=conn.STATUS_OK)
    ]


class TestCollectState:
    def test_signals_passed_in_are_used(self, tmp_path):
        _three_notes(tmp_path)
        state = dash.collect_state(
            dash.ActivityFeed(),
            sovereign_root=tmp_path,
            connectivity_check=_ok_check,
            signals=_ok_field(halt=0),
            halt_ids=_three_ids(),
        )
        assert state.halts_count == 3
        assert state.halts_open == 0
        assert "signal ledger" in state.halts_open_source

    def test_tui_path_reads_the_ledger_of_its_own_root(self, tmp_path):
        """No signals passed: the TUI reads the ledger itself, at ITS root.
        A tmp root has no ledger, so the answer is not measured, never 0."""
        _three_notes(tmp_path)
        state = dash.collect_state(
            dash.ActivityFeed(), sovereign_root=tmp_path, connectivity_check=_ok_check
        )
        assert state.halts_count == 3
        assert state.halts_open is None
        assert state.halts_open_source.startswith("not measured")


@pytest.fixture
def isolated_snapshot(monkeypatch, tmp_path):
    readers.reset_caches()
    monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: None)
    monkeypatch.setattr(readers, "read_guardian", lambda: None)
    monkeypatch.setattr(conn, "_launchctl_print_text", lambda label: None)
    monkeypatch.setattr(
        conn,
        "_http_probe",
        lambda url, timeout=2.0: {"http_status": None, "body": "", "error": "mocked"},
    )
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    yield tmp_path
    readers.reset_caches()


class TestSnapshot:
    def test_files_on_disk_and_open_in_the_ledger_are_two_numbers(
        self, isolated_snapshot, monkeypatch
    ):
        _three_notes(isolated_snapshot)
        monkeypatch.setattr(web, "heartbeat_field", lambda: _ok_field(halt=0))
        monkeypatch.setattr(web, "halt_signal_ids", lambda root=None: _three_ids())
        snap = web.build_snapshot()
        assert snap["halts_count"] == 3
        assert snap["halts_open"] == 0
        assert "signal ledger" in snap["halts_open_source"]

    def test_blind_ledger_is_none_not_zero(self, isolated_snapshot, monkeypatch):
        _three_notes(isolated_snapshot)
        monkeypatch.setattr(
            web,
            "heartbeat_field",
            lambda: {"error": "not_scanned", "ingestion": "never", "measured": False},
        )
        snap = web.build_snapshot()
        assert snap["halts_count"] == 3
        assert snap["halts_open"] is None
        assert snap["halts_open_source"].startswith("not measured")

    def test_the_two_keys_are_appended_last(self, isolated_snapshot, monkeypatch):
        monkeypatch.setattr(web, "heartbeat_field", lambda: _ok_field())
        keys = list(web.build_snapshot().keys())
        # stack_time was appended after them on 2026-12-01, and more keys
        # after it on 2026-12-02 (version 2 console): pinned by position.
        assert keys[21:23] == ["halts_open", "halts_open_source"]
        assert keys.index("halts_count") == 2

    def test_snapshot_is_json(self, isolated_snapshot, monkeypatch):
        monkeypatch.setattr(web, "heartbeat_field", lambda: _ok_field())
        json.dumps(web.build_snapshot())


# ── the TUI line ─────────────────────────────────────────────────────────────


def _state(**over):
    defaults = {
        "timestamp": 1700000000.0,
        "connectivity_summary": {
            "overall": conn.STATUS_OK,
            "counts": {conn.STATUS_OK: 0},
            "endpoints": [],
            "timestamp": 1700000000.0,
        },
        "bridge_stats": dash.BridgeStats(),
        "feed": [],
    }
    defaults.update(over)
    return dash.DashboardState(**defaults)


class TestTuiLine:
    def test_closed_notes_on_file_are_history_not_an_alarm(self):
        out = dash.render_state(_state(halts_count=3, halts_open=0), color=False)
        assert "⛔" not in out
        assert "3 notes on file" in out

    def test_open_halts_are_the_alarm(self):
        out = dash.render_state(_state(halts_count=3, halts_open=2), color=False)
        assert "⛔ 2 open halt" in out
        assert "3 notes on file" in out

    def test_unmeasured_falls_back_to_the_file_count_hot(self):
        out = dash.render_state(_state(halts_count=3, halts_open=None), color=False)
        assert "⛔ 3 halt note" in out
        assert "open count not measured" in out

    def test_nothing_at_all_prints_nothing(self):
        out = dash.render_state(_state(halts_count=0, halts_open=0), color=False)
        assert "halt" not in out


# ── the page ─────────────────────────────────────────────────────────────────


def _app_js() -> str:
    return (STATIC_DIR / "app.js").read_text(encoding="utf-8")


def _extract_halt_reading() -> str:
    js = _app_js()
    m = re.search(r"function haltReading\(snapshot\) \{.*?\n\}\n", js, re.S)
    assert m, "app.js has no top-level haltReading(snapshot)"
    return m.group(0)


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node not installed")
class TestPageHaltReading:
    """Runs app.js's own haltReading() under node, so the page's choice of the
    hot number is executed, not only grepped."""

    def _run(self, snapshot: dict) -> dict:
        src = _extract_halt_reading()
        prog = src + f"\nprocess.stdout.write(JSON.stringify(haltReading({json.dumps(snapshot)})));"
        out = subprocess.run([NODE, "-e", prog], capture_output=True, text=True, timeout=20)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)

    def test_open_zero_is_cold_and_files_are_history(self):
        r = self._run({"halts_count": 3, "halts_open": 0, "halts_open_source": "signal ledger"})
        assert r["hot"] == 0
        assert r["critical"] is False
        assert r["sub"] == "3 notes on file"

    def test_open_halts_are_hot(self):
        r = self._run({"halts_count": 3, "halts_open": 1})
        assert r["hot"] == 1 and r["critical"] is True
        assert r["label"] == "HALTS OPEN"

    def test_unmeasured_falls_back_to_files_hot(self):
        r = self._run(
            {"halts_count": 3, "halts_open": None, "halts_open_source": "not measured: x"}
        )
        assert r["hot"] == 3 and r["critical"] is True
        assert "not measured" in r["sub"]

    def test_unmeasured_with_no_files_is_not_critical(self):
        r = self._run({"halts_count": 0, "halts_open": None})
        assert r["critical"] is False

    def test_old_snapshot_without_the_key_falls_back(self):
        r = self._run({"halts_count": 2})
        assert r["hot"] == 2 and r["critical"] is True


class TestPageWiring:
    def test_incident_strip_and_tile_use_halt_reading(self):
        js = _app_js()
        incident = js[
            js.index("function renderIncident") : js.index("function renderIncident") + 3000
        ]
        assert "haltReading(snapshot)" in incident
        assert "snapshot.halts_count > 0" not in incident
        cells = js[js.index("function metabolismCells") : js.index("function renderSpiral")]
        assert "haltReading(snapshot)" in cells

    def test_app_js_parses(self):
        if NODE is None:
            pytest.skip("node not installed")
        out = subprocess.run(
            [NODE, "--check", str(STATIC_DIR / "app.js")], capture_output=True, text=True
        )
        assert out.returncode == 0, out.stderr


# ── HQ review F3: a note newer than the last scan fails closed ───────────────
#
# The lag the first build named: the console reads the ledger without
# scanning, so a NEW halt note is not an open signal until the next scan (hq-
# pulse calls signals_summary about every 900 s). Until then the old build
# showed HALTS OPEN 0, cold. Now: if any note on disk is newer than the
# reading's scanned_at, or scanned_at is missing or unparseable, the open
# count is not measured and the tile shows the file count hot, as before.

SCANNED = "2026-11-14T07:17:42.229Z"
SCANNED_EPOCH = 1794640662.229  # 2026-11-14T07:17:42.229Z


class TestNoteNewerThanScan:
    def test_epoch_constant_is_right(self):
        from datetime import datetime

        assert datetime.fromisoformat(SCANNED.replace("Z", "+00:00")).timestamp() == SCANNED_EPOCH

    def test_notes_older_than_the_scan_keep_the_ledger_number(self):
        n, _ = dash.halts_open_reading(_ok_field(halt=0), newest_note_mtime=SCANNED_EPOCH - 60)
        assert n == 0

    def test_no_notes_on_disk_keeps_the_ledger_number(self):
        n, _ = dash.halts_open_reading(_ok_field(halt=0), newest_note_mtime=None)
        assert n == 0

    def test_a_note_newer_than_the_scan_is_not_measured(self):
        n, src = dash.halts_open_reading(_ok_field(halt=0), newest_note_mtime=SCANNED_EPOCH + 1)
        assert n is None
        assert src == "not measured: a halt note is newer than the last ledger scan"

    @pytest.mark.parametrize("scanned_at", [None, "", "yesterday", 12345])
    def test_missing_or_unparseable_scanned_at_is_not_measured(self, scanned_at):
        n, src = dash.halts_open_reading(
            _ok_field(halt=0, scanned_at=scanned_at), newest_note_mtime=None
        )
        assert n is None
        assert src.startswith("not measured")

    def test_collect_state_passes_the_newest_note_time(self, tmp_path):
        import os

        _three_notes(tmp_path)
        newest = tmp_path / "daemons" / "halts" / "c.md"
        os.utime(newest, (SCANNED_EPOCH + 30, SCANNED_EPOCH + 30))
        for name in ("a.md", "b.md"):
            p = tmp_path / "daemons" / "halts" / name
            os.utime(p, (SCANNED_EPOCH - 3600, SCANNED_EPOCH - 3600))
        state = dash.collect_state(
            dash.ActivityFeed(),
            sovereign_root=tmp_path,
            connectivity_check=_ok_check,
            signals=_ok_field(halt=0),
        )
        assert state.halts_count == 3
        assert state.halts_open is None
        assert "newer than the last ledger scan" in state.halts_open_source

    def test_collect_state_with_old_notes_keeps_the_ledger_number(self, tmp_path):
        import os

        _three_notes(tmp_path)
        for name in ("a.md", "b.md", "c.md"):
            p = tmp_path / "daemons" / "halts" / name
            os.utime(p, (SCANNED_EPOCH - 3600, SCANNED_EPOCH - 3600))
        state = dash.collect_state(
            dash.ActivityFeed(),
            sovereign_root=tmp_path,
            connectivity_check=_ok_check,
            signals=_ok_field(halt=0),
            halt_ids=_three_ids(),
        )
        assert state.halts_open == 0

    def test_a_note_within_the_stamps_millisecond_is_not_newer(self):
        """`scanned_at` is truncated to the millisecond; a note inside that
        millisecond must not read as newer than the scan (round 4)."""
        n, _ = dash.halts_open_reading(_ok_field(halt=0), newest_note_mtime=SCANNED_EPOCH + 0.0005)
        assert n == 0

    def test_the_tui_then_shows_the_file_count_hot(self):
        out = dash.render_state(_state(halts_count=4, halts_open=None), color=False)
        assert "⛔ 4 halt note(s), open count not measured" in out


# ── HQ review round 4, R1: membership, not time ──────────────────────────────
#
# `scanned_at` is stamped at the END of scan_all, and the halt scanner runs
# before the guardian and thread scanners, so a note's mtime against
# `scanned_at` is not a sound bound. Reproduced by an independent reviewer:
# (1) a note written mid-sweep, after the halt scanner ran; (2) a note moved
# or copied in with an older mtime. Both read "0 open" with no ledger row for
# the note. The fix: every note on disk must have a row under the id the halt
# scanner itself gives it.


def _measured_scan(root: Path, provider=None) -> None:
    from sovereign_stack import signal_ledger as sl

    sl.scan_all(root, guardian_provider=provider or (lambda: {"issues": []}))


class TestHaltMembership:
    def test_pure_reading_with_every_note_recorded_returns_the_count(self):
        from sovereign_stack import signal_ledger as sl

        ids = frozenset(sl.signal_id_for_native("halt", n) for n in ("a.md", "b.md"))
        n, _ = dash.halts_open_reading(_ok_field(halt=1), note_names=["a.md", "b.md"], halt_ids=ids)
        assert n == 1

    def test_pure_reading_with_a_note_missing_its_row_is_not_measured(self):
        from sovereign_stack import signal_ledger as sl

        ids = frozenset({sl.signal_id_for_native("halt", "a.md")})
        n, src = dash.halts_open_reading(
            _ok_field(halt=0), note_names=["a.md", "b.md"], halt_ids=ids
        )
        assert n is None
        assert src == dash.NOTE_WITHOUT_ROW

    def test_pure_reading_with_notes_and_no_membership_is_not_measured(self):
        n, src = dash.halts_open_reading(_ok_field(halt=0), note_names=["a.md"], halt_ids=None)
        assert n is None
        assert src.startswith("not measured")

    def test_path_1_note_written_during_a_sweep(self, tmp_path):
        """The provider runs after the halt scanner, so the note it writes is
        older than the stamp and has no row."""
        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")

        def provider():
            import os
            import time

            late = halts / "late.md"
            late.write_text("halt written mid-sweep")
            # A second back, so the scan stamp's millisecond truncation cannot
            # make this note look newer than the scan and let the time rule
            # (F3) catch it by accident: this test is about membership.
            os.utime(late, (time.time() - 1, time.time() - 1))
            return {"issues": []}

        _measured_scan(tmp_path, provider)
        state = dash.collect_state(
            dash.ActivityFeed(), sovereign_root=tmp_path, connectivity_check=_ok_check
        )
        assert state.halts_count == 2
        assert state.halts_open is None, state.halts_open_source
        assert state.halts_open_source == dash.NOTE_WITHOUT_ROW

    def test_path_2_note_copied_in_with_an_older_mtime(self, tmp_path):
        import os

        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        _measured_scan(tmp_path)
        old = halts / "old.md"
        old.write_text("copied in with cp -p")
        os.utime(old, (SCANNED_EPOCH - 86400, SCANNED_EPOCH - 86400))
        state = dash.collect_state(
            dash.ActivityFeed(), sovereign_root=tmp_path, connectivity_check=_ok_check
        )
        assert state.halts_count == 2
        assert state.halts_open is None, state.halts_open_source
        assert state.halts_open_source == dash.NOTE_WITHOUT_ROW

    def test_ordinary_case_every_note_recorded_returns_the_count(self, tmp_path):
        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        (halts / "b.md").write_text("halt")
        _measured_scan(tmp_path)
        state = dash.collect_state(
            dash.ActivityFeed(), sovereign_root=tmp_path, connectivity_check=_ok_check
        )
        assert state.halts_count == 2
        assert state.halts_open == 2, state.halts_open_source


class TestHaltSignalIds:
    def test_ids_are_the_scanners_own(self, tmp_path):
        from sovereign_stack import signal_ledger as sl

        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        _measured_scan(tmp_path)
        rows = [r for r in sl.load_latest(tmp_path).values() if r["source"] == "halt"]
        assert {r["signal_id"] for r in rows} == sl.halt_signal_ids(tmp_path)
        assert sl.signal_id_for_native("halt", "a.md") in sl.halt_signal_ids(tmp_path)

    def test_a_closed_halt_still_has_its_row(self, tmp_path):
        from sovereign_stack import signal_ledger as sl

        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        _measured_scan(tmp_path)
        sid = sl.signal_id_for_native("halt", "a.md")
        sl.ack_signal(sid, actor="watch-2/3", state="dismissed", reason="retired", root=tmp_path)
        assert sid in sl.halt_signal_ids(tmp_path)

    def test_no_ledger_is_none(self, tmp_path):
        from sovereign_stack import signal_ledger as sl

        assert sl.halt_signal_ids(tmp_path) is None

    def test_corrupt_rows_are_none(self, tmp_path):
        from sovereign_stack import signal_ledger as sl

        _measured_scan(tmp_path)
        with sl.ledger_path(tmp_path).open("a", encoding="utf-8") as f:
            f.write('{"signal_id": 5}\n')
        assert sl.halt_signal_ids(tmp_path) is None

    def test_a_new_row_is_seen_after_the_ledger_grows(self, tmp_path):
        from sovereign_stack import signal_ledger as sl

        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        _measured_scan(tmp_path)
        assert sl.signal_id_for_native("halt", "b.md") not in sl.halt_signal_ids(tmp_path)
        sl.open_signal(
            source="halt", native_id="b.md", produced_at="2026-11-14T00:00:00Z", root=tmp_path
        )
        assert sl.signal_id_for_native("halt", "b.md") in sl.halt_signal_ids(tmp_path)


class TestSnapshotReadsMembershipFirst:
    def test_membership_is_read_before_the_count(self, isolated_snapshot, monkeypatch):
        """Read first, membership can only be OLDER than the count: a note with
        a row in it has that row in the count's read too (append-only ledger),
        so the pair can never say 0 for a note the count has not seen."""
        order = []

        def ids(root=None):
            order.append("ids")
            return frozenset()

        def field():
            order.append("count")
            return _ok_field(halt=0)

        monkeypatch.setattr(web, "halt_signal_ids", ids)
        monkeypatch.setattr(web, "heartbeat_field", field)
        web.build_snapshot()
        assert order[:2] == ["ids", "count"]


class TestCollectStateMembershipOrder:
    """HQ review round 5, R7: membership must never be read AFTER the count."""

    def test_signals_given_without_halt_ids_is_not_measured(self, tmp_path):
        """The reviewer's sequence: read the count, then a halt opens with a new
        note, then collect_state(signals=old). Reading membership inside
        collect_state would see the new row and certify a count that never saw
        it."""
        import os

        from sovereign_stack import signal_ledger as sl

        halts = tmp_path / "daemons" / "halts"
        halts.mkdir(parents=True)
        (halts / "a.md").write_text("halt")
        _measured_scan(tmp_path)
        sl.ack_signal(
            sl.signal_id_for_native("halt", "a.md"),
            actor="watch-2/3",
            state="dismissed",
            reason="retired",
            root=tmp_path,
        )
        old = sl.heartbeat_field(tmp_path)
        assert old["by_source"]["halt"] == 0
        new = halts / "b.md"
        new.write_text("a new halt")
        # Older than the scan stamp, so the time rule (F3) cannot catch it and
        # only the order of the two reads decides the answer.
        stamp = dash._parse_scanned_at(old["scanned_at"]) - 60
        os.utime(new, (stamp, stamp))
        sl.open_signal(
            source="halt", native_id="b.md", produced_at="2026-11-14T00:00:00Z", root=tmp_path
        )
        state = dash.collect_state(
            dash.ActivityFeed(),
            sovereign_root=tmp_path,
            connectivity_check=_ok_check,
            signals=old,
        )
        assert state.halts_open is None, state.halts_open_source
        assert state.halts_open_source.startswith("not measured")

    def test_terminal_path_reads_membership_before_the_count(self, tmp_path, monkeypatch):
        order = []

        def ids(root):
            order.append("ids")
            return frozenset()

        def count(root):
            order.append("count")
            return _ok_field(halt=0)

        monkeypatch.setattr(dash, "_read_halt_ids", ids)
        monkeypatch.setattr(dash, "_read_signals", count)
        dash.collect_state(
            dash.ActivityFeed(), sovereign_root=tmp_path, connectivity_check=_ok_check
        )
        assert order == ["ids", "count"]


# ── HQ review round 4, R5: the two readers left behind ───────────────────────


class TestCliJson:
    def test_once_json_carries_the_open_pair(self, capsys, monkeypatch, tmp_path):
        from sovereign_stack import dashboard_cli as cli

        monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
        _three_notes(tmp_path)
        monkeypatch.setattr(conn, "_launchctl_print_text", lambda label: None)
        monkeypatch.setattr(
            conn,
            "_http_probe",
            lambda url, timeout=2.0: {"http_status": None, "body": "", "error": "mocked"},
        )
        assert cli.main(["--once", "--json", "--no-bridge", "--no-color"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["halts_count"] == 3
        assert "halts_open" in data and data["halts_open"] is None
        assert data["halts_open_source"].startswith("not measured")


@pytest.mark.skipif(NODE is None, reason="node not installed")
class TestPageTileSource:
    def _run(self, snapshot: dict) -> dict:
        return TestPageHaltReading()._run(snapshot)

    def test_measured_open_is_marked_as_the_ledger(self):
        assert self._run({"halts_count": 3, "halts_open": 0})["src"] == "ledger"

    def test_fallback_file_count_is_marked_local(self):
        assert self._run({"halts_count": 3, "halts_open": None})["src"] == "local"

    def test_the_tile_takes_its_mark_from_the_reading(self):
        js = _app_js()
        cells = js[js.index("function metabolismCells") : js.index("function renderSpiral")]
        assert "src: halt.src" in cells
