"""An empty listener read is a failed measurement, never a clean box.

HQ review of lane 2026-11-14_console-halts-guardian-24h, F1. HQ ran
``_evaluate_status([], services, expected)`` on the first build and got health
100, "No issues detected", listeners 0. The process that runs this check is
itself a listener (the SSE server on 3434, the console on 3435), so zero
parsed listeners means the probe failed. Wanted: ``health_score`` None and one
stable issue string, through both probes, the page, the terminal dashboard and
the signal ledger.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from sovereign_stack import dashboard_readers as R
from sovereign_stack import guardian_tools as gt
from sovereign_stack import signal_ledger as sl

HEADER = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME"
NOT_READ = "listeners not read: the probe returned nothing"
NO_EXPECTED = {"status": "absent", "every_interface_commands": [], "lan_ports": []}
STATIC = Path(R.__file__).parent / "dashboard_web_static"


class TestScorer:
    @pytest.mark.parametrize("lines", [[], [""], [HEADER], [HEADER, "  "]])
    def test_zero_parsed_listeners_is_not_measured(self, lines):
        result = gt._evaluate_status(lines, {"ollama": False, "sovereign": True}, NO_EXPECTED)
        assert result["health_score"] is None
        assert result["issues"] == [NOT_READ]
        assert result["listeners"] is None
        assert result["distinct_ports"] is None

    def test_the_issue_string_is_stable(self):
        assert gt.LISTENERS_NOT_READ_ISSUE == NOT_READ
        assert not any(ch.isdigit() for ch in NOT_READ)

    def test_unreadable_lines_and_nothing_else_is_still_not_measured(self):
        result = gt._evaluate_status(["garbage line"], {}, NO_EXPECTED)
        assert result["health_score"] is None
        assert NOT_READ in result["issues"]
        assert gt.UNPARSED_ISSUE in result["issues"]

    def test_one_real_listener_is_measured(self):
        line = "Python 1 t 4u IPv4 0xd 0t0 TCP 127.0.0.1:3434 (LISTEN)"
        assert gt._evaluate_status([line], {}, NO_EXPECTED)["health_score"] == 100


class TestStatusAsync:
    def test_failed_lsof_with_no_output_is_not_measured(self):
        async def fake_run_cmd(cmd, timeout=10):
            if cmd[0].endswith("lsof"):
                return "", "lsof: something went wrong", 1
            return "", "", 1

        with patch.object(gt, "_run_cmd", side_effect=fake_run_cmd):
            result = asyncio.run(gt._status_async())
        assert result["health_score"] is None
        assert result["issues"] == [NOT_READ]

    def test_status_async_resolves_its_tools_through_the_readers_resolver(self, monkeypatch):
        """The SSE process must not depend on its PATH for lsof (/usr/sbin).

        Independent of this machine (review round 4, R6): the resolver itself
        is tested in test_guardian_probe_abspath.py; this pins only that
        `_status_async` runs every tool through that SAME resolver, so a stub
        resolver stands in for the filesystem."""
        resolved = []

        def fake_resolve(name):
            resolved.append(name)
            return f"/resolved/{name}"

        monkeypatch.setattr(R, "_resolve_tool", fake_resolve)
        seen = []

        async def fake_run_cmd(cmd, timeout=10):
            seen.append(list(cmd))
            return "", "", 1

        with patch.object(gt, "_run_cmd", side_effect=fake_run_cmd):
            asyncio.run(gt._status_async())
        assert seen[0][0] == "/resolved/lsof"
        assert [argv[0] for argv in seen[1:]] == ["/resolved/pgrep"] * len(gt.SERVICE_PROBES)
        assert resolved.count("lsof") == 1


class TestReaders:
    def _probe_with(self, monkeypatch, returncode, stdout):
        monkeypatch.setattr(R, "_refuse_external_probe", lambda *_a, **_k: None)

        class _Result:
            pass

        def _fake_run(argv, **_kw):
            r = _Result()
            r.returncode = returncode
            r.stdout = stdout if argv[0].endswith("lsof") else ""
            return r

        monkeypatch.setattr(R.subprocess, "run", _fake_run)

    @pytest.mark.parametrize("returncode,stdout", [(1, ""), (1, HEADER + "\n"), (0, "")])
    def test_read_guardian_reports_not_measured(self, monkeypatch, returncode, stdout):
        self._probe_with(monkeypatch, returncode, stdout)
        R.reset_caches()
        try:
            got = R.read_guardian()
        finally:
            R.reset_caches()
        assert got is not None, "a failed lsof is the not-measured path, not a missing panel"
        assert got["health_score"] is None
        assert got["issues"] == [NOT_READ]
        assert got["issue_count"] == 1

    def test_ledger_files_one_stable_signal_for_the_condition(self, tmp_sovereign_root):
        payload = {
            "source": "guardian_tools._evaluate_status",
            "health_score": None,
            "issues": [NOT_READ],
            "issue_count": 1,
        }
        assert sl.scan_guardian(tmp_sovereign_root, provider=lambda: payload).opened == 1
        assert sl.scan_guardian(tmp_sovereign_root, provider=lambda: payload).opened == 0


class TestPageAndTerminal:
    def test_page_ring_renders_a_none_score_as_unknown(self):
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        assert "if (score == null) return 'is-unknown';" in js
        assert "label.textContent = score == null ? '—' : String(score);" in js

    def test_terminal_dashboard_does_not_read_the_guardian(self):
        """Measured: the terminal dashboard (dashboard.py, dashboard_cli.py)
        has no guardian section, so a None score cannot reach it. If one is
        added, it must handle None; this test is the reminder."""
        for name in ("dashboard.py", "dashboard_cli.py"):
            src = (Path(R.__file__).parent / name).read_text(encoding="utf-8")
            assert "health_score" not in src, name
