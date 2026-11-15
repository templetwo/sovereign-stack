"""The guardian probe must not depend on PATH for system binaries.

RED on 52f1f1b: `lsof` is /usr/sbin/lsof, and the dashboard daemon's launchd
plist PATH is venv/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin -- no
/usr/sbin. A bare ["lsof", ...] raises FileNotFoundError inside the daemon and
read_guardian() fails soft to None, so the panel renders "no data" while the
same code works from an interactive shell. Measured live 2026-08-30 22:09 EDT.
"""

import os
import shutil

import pytest

from sovereign_stack import dashboard_readers as R


def _launchd_like_path(monkeypatch):
    """The daemon's real PATH: everything except /usr/sbin."""
    monkeypatch.setenv(
        "PATH",
        "/Users/tony_studio/sovereign-stack/venv/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    )


@pytest.mark.skipif(not os.path.exists("/usr/sbin/lsof"), reason="no /usr/sbin/lsof here")
def test_lsof_resolves_when_usr_sbin_is_not_on_path(monkeypatch):
    _launchd_like_path(monkeypatch)
    assert shutil.which("lsof") is None, "precondition: lsof must be off PATH for this test"
    assert R._resolve_tool("lsof") == "/usr/sbin/lsof"


def test_resolve_tool_prefers_path_when_present():
    assert R._resolve_tool("pgrep") == shutil.which("pgrep") or R._resolve_tool("pgrep").endswith(
        "/pgrep"
    )


def test_resolve_tool_returns_bare_name_when_nothing_resolves(monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(R, "_PROBE_SEARCH_DIRS", ())
    assert R._resolve_tool("definitely-not-a-real-binary") == "definitely-not-a-real-binary"


@pytest.mark.skipif(not os.path.exists("/usr/sbin/lsof"), reason="no /usr/sbin/lsof here")
def test_guardian_probe_invokes_lsof_by_absolute_path(monkeypatch):
    """The end-to-end shape, WITHOUT making a real probe.

    tests/conftest.py's autouse `_no_live_dashboard_probes` guard forbids real
    lsof/pgrep calls from the suite -- correctly, and an earlier draft of this
    test tried to make one and was refused by it. So: neutralise the guard for
    this one test, stub subprocess.run, and assert on the ARGV the probe builds.
    That is the actual defect -- a bare name vs a resolved path -- and it needs
    no external process at all.
    """
    _launchd_like_path(monkeypatch)
    monkeypatch.setattr(R, "_refuse_external_probe", lambda *_a, **_k: None)

    seen = []

    class _Result:
        stdout = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
        returncode = 0  # subprocess.CompletedProcess always carries one

    def _fake_run(argv, **_kw):
        seen.append(argv)
        return _Result()

    monkeypatch.setattr(R.subprocess, "run", _fake_run)
    R._guardian_probe()

    assert seen, "probe made no subprocess call"
    lsof_argv = seen[0]
    assert lsof_argv[0] == "/usr/sbin/lsof", (
        f"probe must resolve lsof to an absolute path under the daemon's PATH, got {lsof_argv[0]!r}"
    )
    for argv in seen[1:]:
        assert os.path.isabs(argv[0]), f"probe called {argv[0]!r} by bare name"


# ── Lane 2026-11-14 (console-halts-guardian-24h, fix 2) ─────────────────────


def test_guardian_probe_uses_the_shared_service_probes(monkeypatch):
    """The names and match commands live in ONE place,
    guardian_tools.SERVICE_PROBES, used by both probes. This file's probe used
    to carry its own `pgrep -x sovereign`, which matched nothing here."""
    from sovereign_stack import guardian_tools as gt

    monkeypatch.setattr(R, "_refuse_external_probe", lambda *_a, **_k: None)
    seen = []

    class _Result:
        stdout = ""
        returncode = 0  # subprocess.CompletedProcess always carries one

    def _fake_run(argv, **_kw):
        seen.append(argv)
        return _Result()

    monkeypatch.setattr(R.subprocess, "run", _fake_run)
    services = R._guardian_probe()[1]
    assert [argv[1:] for argv in seen[1:]] == [list(a) for _, a in gt.SERVICE_PROBES]
    assert list(services) == [n for n, _ in gt.SERVICE_PROBES]


def test_read_guardian_carries_the_new_keys_and_reads_the_expected_list(monkeypatch, tmp_path):
    import json as _json

    monkeypatch.setenv("GUARDIAN_ROOT", str(tmp_path))
    (tmp_path / "expected_listeners.json").write_text(
        _json.dumps({"every_interface_commands": ["rapportd"], "lan_ports": [8090]})
    )
    lines = [
        "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME",
        "rapportd 686 t 11u IPv4 0xa 0t0 TCP *:49350 (LISTEN)",
        "rapportd 686 t 12u IPv6 0xb 0t0 TCP *:49350 (LISTEN)",
        "beszel 9 t 3u IPv4 0xc 0t0 TCP 192.168.1.191:8090 (LISTEN)",
        "Python 7 t 4u IPv4 0xd 0t0 TCP 127.0.0.1:3435 (LISTEN)",
    ]
    monkeypatch.setattr(R, "_guardian_probe", lambda: (lines, {"ollama": False, "sovereign": True}))
    R.reset_caches()
    try:
        got = R.read_guardian()
    finally:
        R.reset_caches()
    assert got["listeners"] == 4
    assert got["distinct_ports"] == 3
    assert got["bind_scopes"] == {"loopback": 1, "specific_address": 1, "every_interface": 2}
    assert got["expected_listeners"]["status"] == "found"
    assert got["issues"] == [] and got["health_score"] == 100
    assert got["services"]["sovereign"] is True
