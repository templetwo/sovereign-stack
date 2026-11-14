"""The ledger certificate is renewed BEFORE it lapses (HQ review, finding 4).

Lane 2026-11-14_console-halts-guardian-24h. Read from the code: a valid
marker inside its freshness bound (3600 s) made ``_refresh_decision`` answer
``skip``, and only a stale one answered ``refresh``. The only clocked caller is
HQ's pulse job, every 900 s, and 3600 is exactly four pulses, so the pulse that
lands just before the lapse skipped. Every reader that does not scan (the
console, the bridge heartbeat) then got the blind stale field until the next
pulse: up to 900 s of every cycle, which drops the console's halt tile back to
the red file count.

The fix: a valid, matching marker is due for ``refresh`` once its age passes a
renewal point, half of its own bound by default. Readers still judge by the
full bound, and the refuse/initialize cases do not change.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sovereign_stack import signal_ledger as sl


def _guardian_ok(root: Path) -> None:
    (root / "guardian").mkdir(parents=True, exist_ok=True)
    (root / "guardian" / "status.json").write_text('{"issues": []}', encoding="utf-8")


def _marker(root: Path) -> dict:
    return json.loads(sl.scan_marker_path(root).read_text(encoding="utf-8"))


def _write_marker(root: Path, marker: dict) -> None:
    sl.scan_marker_path(root).write_text(json.dumps(marker, sort_keys=True) + "\n")


def _scanned(root: Path) -> tuple[dict, datetime, int]:
    _guardian_ok(root)
    sl.open_signal(
        source="halt", native_id="fixture.md", produced_at="2026-08-01T00:00:00Z", root=root
    )
    sl.scan_all(root)
    marker = _marker(root)
    scanned = datetime.fromisoformat(marker["scanned_at"].replace("Z", "+00:00"))
    bound = marker.get("max_age_seconds") or sl.marker_max_age_seconds()
    return marker, scanned, int(bound)


def _age_marker(root: Path, fraction: float) -> int:
    """Move the marker's scanned_at back so its age is ``fraction`` of its bound."""
    marker = _marker(root)
    bound = int(marker.get("max_age_seconds") or sl.marker_max_age_seconds())
    then = datetime.now(timezone.utc) - timedelta(seconds=fraction * bound)
    marker["scanned_at"] = then.strftime("%Y-%m-%dT%H:%M:%S.") + f"{then.microsecond // 1000:03d}Z"
    _write_marker(root, marker)
    return bound


class TestDecision:
    def test_renewal_fraction_is_one_named_half(self):
        assert sl.MARKER_RENEWAL_FRACTION == 0.5

    def test_young_marker_is_skipped(self, tmp_sovereign_root):
        _, scanned, bound = _scanned(tmp_sovereign_root)
        now = scanned + timedelta(seconds=0.4 * bound)
        assert sl._refresh_decision(tmp_sovereign_root, now=now) == ("skip", None)

    def test_marker_past_the_renewal_point_is_refreshed(self, tmp_sovereign_root):
        _, scanned, bound = _scanned(tmp_sovereign_root)
        now = scanned + timedelta(seconds=0.6 * bound)
        assert sl._refresh_decision(tmp_sovereign_root, now=now) == ("refresh", None)

    def test_stale_marker_is_still_refreshed(self, tmp_sovereign_root):
        _, scanned, bound = _scanned(tmp_sovereign_root)
        now = scanned + timedelta(seconds=1.5 * bound)
        assert sl._refresh_decision(tmp_sovereign_root, now=now) == ("refresh", None)

    def test_renewal_point_follows_the_markers_own_bound(self, tmp_sovereign_root):
        marker, scanned, _ = _scanned(tmp_sovereign_root)
        marker["max_age_seconds"] = 1000
        _write_marker(tmp_sovereign_root, marker)
        root = tmp_sovereign_root
        assert sl._refresh_decision(root, now=scanned + timedelta(seconds=400))[0] == "skip"
        assert sl._refresh_decision(root, now=scanned + timedelta(seconds=600))[0] == "refresh"

    @pytest.mark.parametrize("fraction", [0.1, 0.4, 0.6, 1.5])
    def test_unparseable_marker_is_refused_at_any_age(self, tmp_sovereign_root, fraction):
        _, scanned, bound = _scanned(tmp_sovereign_root)
        sl.scan_marker_path(tmp_sovereign_root).write_text("{not json\n")
        now = scanned + timedelta(seconds=fraction * bound)
        decision, error = sl._refresh_decision(tmp_sovereign_root, now=now)
        assert decision == "refuse" and error

    @pytest.mark.parametrize("fraction", [0.1, 0.4, 0.6, 1.5])
    def test_damaged_ledger_is_refused_at_any_age(self, tmp_sovereign_root, fraction):
        _, scanned, bound = _scanned(tmp_sovereign_root)
        sl.ledger_path(tmp_sovereign_root).write_text("")
        now = scanned + timedelta(seconds=fraction * bound)
        decision, error = sl._refresh_decision(tmp_sovereign_root, now=now)
        assert decision == "refuse" and error

    def test_no_marker_still_initializes(self, tmp_sovereign_root):
        assert sl._refresh_decision(tmp_sovereign_root) == ("initialize", None)


class TestReaders:
    def test_a_read_without_a_scan_past_the_renewal_point_still_says_ok(self, tmp_sovereign_root):
        _scanned(tmp_sovereign_root)
        _age_marker(tmp_sovereign_root, 0.6)
        field = sl.heartbeat_field(tmp_sovereign_root)
        assert field["measured"] is True
        assert field["ingestion"] == "ok"
        assert field["by_source"]["halt"] == 1

    def test_a_scanning_read_past_the_renewal_point_renews_once(
        self, tmp_sovereign_root, monkeypatch
    ):
        root = tmp_sovereign_root
        _scanned(root)
        _age_marker(root, 0.6)
        aged = _marker(root)["scanned_at"]

        calls = []
        real = sl.scan_all

        def counting(*a, **kw):
            calls.append(1)
            return real(*a, **kw)

        monkeypatch.setattr(sl, "scan_all", counting)
        first = sl.heartbeat_field(root, scan=True)
        assert len(calls) == 1, "the read past the renewal point did not sweep"
        renewed = _marker(root)["scanned_at"]
        assert renewed != aged, "no new certificate was written"
        assert first["measured"] is True and first["ingestion"] == "ok"

        second = sl.heartbeat_field(root, scan=True)
        assert len(calls) == 1, "a read right after a renewal swept again"
        assert _marker(root)["scanned_at"] == renewed
        assert second["ingestion"] == "ok"

    def test_a_renewal_files_nothing_twice(self, tmp_sovereign_root, monkeypatch):
        """open_signal is idempotent on the signal id, so a second sweep over
        the same sources appends no new row."""
        root = tmp_sovereign_root
        _scanned(root)
        before = sl.ledger_path(root).read_bytes()
        _age_marker(root, 0.6)
        sl.heartbeat_field(root, scan=True)
        after = sl.ledger_path(root).read_bytes()
        assert after == before
