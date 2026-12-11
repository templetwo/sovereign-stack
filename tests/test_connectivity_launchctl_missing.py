"""A machine without `launchctl` (Linux, or a container) must not break the console.

`launchctl` exists only on macOS. On GitHub's Linux runner the console's
snapshot raised `FileNotFoundError: 'launchctl'` from the connectivity probe,
which failed five tests that build the snapshot. A launchd service that cannot
be read is "not readable", the same as one that is not loaded, and the HTTP
probe still gets its turn. The same three failures (a missing program, any other
OS error, a timeout) are absorbed in `dashboard._launchctl_service_states`; this
holds `connectivity` to the same rule.
"""

from __future__ import annotations

import subprocess

import pytest

from sovereign_stack import connectivity, dashboard_web

ERRORS = [
    FileNotFoundError(2, "No such file or directory: 'launchctl'"),
    PermissionError(13, "Permission denied: 'launchctl'"),
    subprocess.TimeoutExpired(cmd=["launchctl"], timeout=3.0),
]
IDS = ["missing", "oserror", "timeout"]


def _raising(error):
    def _run(cmd, timeout=5.0):
        raise error

    return _run


@pytest.mark.parametrize("error", ERRORS, ids=IDS)
def test_launchctl_print_text_is_none_when_launchctl_cannot_run(monkeypatch, error):
    monkeypatch.setattr(connectivity, "_run", _raising(error))
    assert connectivity._launchctl_print_text("com.example.demo") is None


@pytest.mark.parametrize("error", ERRORS, ids=IDS)
def test_check_status_returns_without_raising(monkeypatch, error):
    monkeypatch.setattr(connectivity, "_run", _raising(error))
    endpoint = connectivity.Endpoint(
        name="demo",
        label="com.example.demo",
        kind=connectivity.KIND_ALWAYS_ON,
        description="demo",
    )
    status = connectivity.check_status(endpoint)
    assert status.name == "demo"
    assert status.launchctl_state is None
    assert status.pid is None
    assert any("launchctl" in n for n in status.notes)


@pytest.mark.parametrize("error", ERRORS, ids=IDS)
def test_build_snapshot_returns_without_raising(monkeypatch, error):
    monkeypatch.setattr(connectivity, "_run", _raising(error))
    snap = dashboard_web.build_snapshot()
    assert isinstance(snap, dict)
    assert list(snap)[0] == "timestamp"


@pytest.mark.parametrize("error", ERRORS, ids=IDS)
def test_the_owner_actions_report_a_failure_instead_of_raising(monkeypatch, error):
    monkeypatch.setattr(connectivity, "_run", _raising(error))
    endpoint = connectivity.Endpoint(
        name="demo",
        label="com.example.demo",
        kind=connectivity.KIND_ALWAYS_ON,
        description="demo",
    )
    for action in (connectivity.restart, connectivity.start, connectivity.stop):
        result = action(endpoint)
        assert result.ok is False
        assert "launchctl" in result.stderr


@pytest.mark.parametrize("error", ERRORS, ids=IDS)
def test_the_dormant_guarded_restart_reports_a_failure_instead_of_raising(monkeypatch, error):
    service = sorted(dashboard_web._RESTART_LABEL_ALLOWLIST)[0]
    monkeypatch.setattr(dashboard_web, "_RESTART_ENACT_ENABLED", True)
    token = "t" * 16
    import time

    monkeypatch.setitem(dashboard_web._restart_confirm_tokens, token, (service, time.time() + 60))

    def _boom(*a, **k):
        raise error

    monkeypatch.setattr(dashboard_web.subprocess, "run", _boom)
    result = dashboard_web._guarded_restart_confirm(service, token)
    assert result.ok is False
    assert "launchctl" in result.stderr
