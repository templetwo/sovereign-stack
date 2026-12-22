"""scripts/manage, scripts/monitor and the retired scripts/setup_tunnel.sh (2026-12-22).

A service that is down is reported, not a reason for the script to end; and nothing
here asks about, or prints, an address that is not the owner's own.

Everything they call is a fake on a made-up machine: see _script_fakes.py. Where a
test lets a script send a signal, the process is a child that test started itself.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from tests._script_fakes import ADDRESS, BASH, KEY, REPO, SETTING_NAMES, TOPIC, Machine

MANAGE = "scripts/manage"
MONITOR = "scripts/monitor"
RETIRED = "scripts/setup_tunnel.sh"

ME = os.getuid()
RUN = "cloudflared tunnel --metrics 127.0.0.1:20241 run"
STACK_ROW = (99990001, ME, "/made/up/venv/bin/sovereign-sse")
TUNNEL_ROW = (99990003, ME, f"{RUN} madeup-tunnel")

pytestmark = pytest.mark.skipif(not Path(BASH).exists(), reason="needs /bin/bash")


@pytest.fixture
def machine(tmp_path):
    m = Machine(tmp_path)
    m.settings()
    return m


@pytest.mark.parametrize("name", [MANAGE, MONITOR, RETIRED])
def test_the_script_parses(name):
    done = subprocess.run([BASH, "-n", str(REPO / name)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("name", [MANAGE, MONITOR, RETIRED, "start_always_on.sh"])
def test_no_house_address_or_tunnel_name(name):
    text = (REPO / name).read_text()
    assert "templetwo.com" not in text
    assert "run sovereign-stack" not in text


# ── manage ───────────────────────────────────────────────────────────────────


def test_status_with_everything_down_reaches_its_last_line(machine):
    result = machine.run(MANAGE, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SSE Server:     NOT RUNNING" in result.stdout
    assert "Tunnel:         NOT SET" in result.stdout
    assert result.stdout.rstrip().endswith("═\033[0m")


def test_status_with_an_empty_record_reaches_its_last_line(machine):
    (machine.home / ".sovereign" / "chronicle").mkdir()
    result = machine.run(MANAGE, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Domains:     0" in result.stdout


def test_status_when_the_stack_runs_but_does_not_answer(machine):
    machine.processes(STACK_ROW)
    result = machine.run(MANAGE, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "UNHEALTHY" in result.stdout


def test_status_with_a_tunnel_set_up_but_down(machine):
    machine.tunnel_config()
    result = machine.run(MANAGE, "status")
    assert result.returncode == 0
    assert "Tunnel:         NOT RUNNING" in result.stdout


@pytest.mark.parametrize("public_up", [True, False])
def test_status_asks_the_owners_own_address(machine, public_up):
    machine.tunnel_config()
    machine.processes(TUNNEL_ROW)
    if public_up:
        machine.mark("public-up")
    result = machine.run(MANAGE, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert ADDRESS in result.stdout
    assert ("not from outside" in result.stdout) is public_up
    assert ("NO ANSWER" in result.stdout) is not public_up
    assert any(f"{ADDRESS}/health" in call for call in machine.calls("curl"))
    for value in (KEY, TOPIC):
        assert value not in result.stdout + result.stderr


@pytest.mark.parametrize("command", ["status", "health"])
def test_with_no_address_it_says_not_set_and_asks_nobody(machine, command):
    machine.settings(f"BRIDGE_TOKEN={KEY}\n")
    machine.tunnel_config()
    machine.processes(TUNNEL_ROW)
    result = machine.run(MANAGE, command)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not set (PUBLIC_BASE_URL" in result.stdout
    assert not [call for call in machine.calls("curl") if "https://" in call]


def test_start_gives_the_stack_its_key_and_starts_no_tunnel_when_none_is_set(machine):
    result = machine.run(MANAGE, "start")
    # The fake `ps` still shows nothing, so the script reports a failed start: what
    # is tested is what it started, and with what.
    assert "failed to start" in result.stdout
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=right"]
    assert machine.calls("cloudflared") == []


def test_start_with_the_stack_up_and_no_tunnel_set_is_not_a_failure(machine):
    machine.processes(STACK_ROW)
    result = machine.run(MANAGE, "start")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Tunnel not set" in result.stdout


def test_the_tunnels_name_is_read_from_the_owners_config(machine):
    machine.tunnel_config('tunnel: "my-own"  # a note\ningress:\n  - service: http_status:404\n')
    machine.processes(TUNNEL_ROW)
    assert "Name:        my-own\n" in machine.run(MANAGE, "status").stdout


def test_start_runs_the_owners_tunnel_without_the_settings(machine):
    machine.tunnel_config()
    machine.mark("up-3434", "up-8100")
    machine.processes(STACK_ROW)
    machine.run(MANAGE, "start")
    assert machine.calls("cloudflared") == [
        "cloudflared tunnel --metrics 127.0.0.1:20241 run madeup-tunnel"
    ]
    for name in ("cloudflared", "ps", "sleep"):
        assert not machine.names_given_to(name) & SETTING_NAMES, name


@pytest.mark.parametrize("fault", ["held by another program", "answers with no owner"])
def test_start_does_not_give_the_key_to_a_stack_beside_a_port_in_doubt(machine, fault):
    if fault == "answers with no owner":
        machine.mark("hidden-8100")
    else:
        machine.mark("up-8100")
        (machine.state / "command-8100").write_text("/usr/bin/nc -l\n")
    result = machine.run(MANAGE, "start")
    assert result.returncode == 1
    assert machine.calls("sovereign-sse") == []


def test_logs_are_closed_to_others_wherever_a_service_is_started(machine):
    folder = machine.home / ".sovereign"
    for script, args in ((MANAGE, ["start"]), (MONITOR, ["77"])):
        folder.chmod(0o755)
        (folder / "tunnel.log").write_text("an older line\n")
        (folder / "tunnel.log").chmod(0o644)
        machine.tunnel_config()
        machine.processes(STACK_ROW)
        machine.mark("up-3434", "up-8100")
        machine.run(script, *args)
        assert folder.stat().st_mode & 0o777 == 0o700, script
        assert (folder / "tunnel.log").stat().st_mode & 0o777 == 0o600, script
        assert "an older line" in (folder / "tunnel.log").read_text()


def test_one_helper_file_starts_the_tunnel_and_sends_signals():
    for name in (MANAGE, MONITOR, "start_always_on.sh"):
        text = (REPO / name).read_text()
        assert "services.sh" in text, name
        assert "start_tunnel" in text, name
        assert "nohup cloudflared" not in text and "env -u" not in text, name
    for name in (MANAGE, MONITOR):
        assert "kill " not in (REPO / name).read_text(), name
    assert "env -i" in (REPO / "scripts/services.sh").read_text()


def _ask_the_helper(machine, function: str, then: str):
    """Load the shared helpers the way a script does and call one of them."""
    script = machine.clone / "scripts" / "ask"
    script.write_text(f". {machine.clone}/scripts/services.sh\n{function} || exit 9\n{then}\n")
    return machine.run("scripts/ask")


DOUBTS = ["another program", "no owner in sight"]


def _doubt(machine, port: str, fault: str) -> None:
    if fault == "another program":
        machine.mark(f"up-{port}")
        (machine.state / f"command-{port}").write_text("/usr/bin/nc -l\n")
    else:
        machine.mark(f"hidden-{port}")


@pytest.mark.parametrize("port", ["3434", "8100"])
@pytest.mark.parametrize("fault", DOUBTS)
def test_the_settings_helper_refuses_by_itself(machine, port, fault):
    _doubt(machine, port, fault)
    result = _ask_the_helper(machine, "load_settings_for_a_start", "echo loaded")
    assert result.returncode == 9
    assert "loaded" not in result.stdout
    # With no settings file at all it says the same: it never got as far as the file.
    machine.settings_file.unlink()
    again = _ask_the_helper(machine, "load_settings_for_a_start", "echo loaded")
    assert again.returncode == 9
    assert "settings file" not in again.stderr


@pytest.mark.parametrize("port", ["3434", "8100"])
@pytest.mark.parametrize("fault", [*DOUBTS, "nothing there"])
def test_the_tunnel_helper_refuses_by_itself(machine, port, fault):
    machine.tunnel_config()
    machine.mark("up-8100" if port == "3434" else "up-3434")
    if fault != "nothing there":
        _doubt(machine, port, fault)
    result = _ask_the_helper(machine, "prepare_logs; start_tunnel", "sleep 1")
    assert result.returncode == 9
    assert f"port {port} is not held by your own" in result.stderr
    assert machine.calls("cloudflared") == []


def test_both_helpers_go_ahead_when_the_ports_are_ours(machine):
    machine.tunnel_config()
    machine.mark("up-3434", "up-8100")
    done = _ask_the_helper(
        machine, "load_settings_for_a_start", "prepare_logs; start_tunnel; sleep 1; echo went"
    )
    assert done.returncode == 0 and "went" in done.stdout, done.stderr
    assert len(machine.calls("cloudflared")) == 1


def test_manage_start_fails_plainly_when_the_bridge_is_not_up(machine):
    machine.tunnel_config()
    machine.mark("up-3434")
    machine.processes(STACK_ROW)
    result = machine.run(MANAGE, "start")
    assert result.returncode == 1
    assert "The tunnel was not started" in result.stdout + result.stderr
    assert machine.calls("cloudflared") == []


def test_monitor_skips_the_tunnel_and_goes_on_when_a_port_is_in_doubt(machine):
    machine.tunnel_config()
    machine.mark("up-3434", "hidden-8100")
    machine.processes(STACK_ROW)
    result = machine.run(MONITOR, "77")
    assert result.returncode == 3
    assert "Tunnel not started" in result.stdout
    assert machine.calls("cloudflared") == []


def test_start_refuses_without_the_settings_file(machine):
    machine.settings_file.unlink()
    result = machine.run(MANAGE, "start")
    assert result.returncode == 1
    assert machine.calls("sovereign-sse") == []


def test_stop_with_nothing_running_reaches_the_status(machine):
    result = machine.run(MANAGE, "stop")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SSE Server not running" in result.stdout
    assert "Tunnel not running" in result.stdout


# ── Who may be signalled. Each process here is a child this test started ────


@pytest.fixture
def child():
    """A real process of this test's own, so a wrong signal would be seen."""
    children = []

    def start() -> subprocess.Popen:
        children.append(subprocess.Popen(["/bin/sleep", "30"]))
        return children[-1]

    yield start
    for c in children:
        c.kill()
        c.wait()


def _alive(*children) -> bool:
    time.sleep(0.3)
    return all(c.poll() is None for c in children)


@pytest.mark.parametrize("command", ["stop", "restart"])
@pytest.mark.parametrize("case", ["another user", "another name", "two matches"])
@pytest.mark.parametrize("service", ["stack", "tunnel"])
def test_nothing_is_signalled_when_it_is_not_surely_ours(machine, child, service, case, command):
    machine.tunnel_config()
    ours = {
        "stack": f"/made/up/Python {machine.clone}/venv/bin/sovereign-sse",
        "tunnel": f"{RUN} madeup-tunnel",
    }[service]
    other = {
        "stack": "/made/up/Python /another/clone/venv/bin/sovereign-sse",
        "tunnel": f"{RUN} someone-elses",
    }[service]
    one, two = child(), child()
    rows = {
        "another user": [(one.pid, ME + 1, ours)],
        "another name": [(one.pid, ME, other)],
        "two matches": [(one.pid, ME, ours), (two.pid, ME, ours)],
    }[case]
    machine.processes(*rows)
    result = machine.run(MANAGE, command)
    assert _alive(one, two)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "nothing was stopped" in result.stdout
    assert all(str(row[0]) in result.stdout for row in rows)
    if command == "restart":
        assert "Not started again" in result.stdout
        assert machine.calls("sovereign-sse") == []


@pytest.mark.parametrize(
    "command",
    [
        "vim /x/venv/bin/sovereign-sse",
        "tail -f /x/python {clone}/venv/bin/sovereign-sse",
        "less cloudflared tunnel run madeup-tunnel",
        "cloudflared tunnel run madeup-tunnel-2",
        "cloudflared tunnel run",
    ],
)
def test_a_command_that_only_mentions_a_service_is_not_signalled(machine, child, command):
    machine.tunnel_config()
    one = child()
    machine.processes((one.pid, ME, command.format(clone=machine.clone)))
    machine.run(MANAGE, "stop")
    assert _alive(one)


def test_stop_signals_the_one_stack_and_the_one_tunnel_that_are_ours(machine, child):
    machine.tunnel_config()
    stack, tunnel, stranger = child(), child(), child()
    machine.processes(
        (stack.pid, ME, f"/made/up/Python {machine.clone}/venv/bin/sovereign-sse"),
        (tunnel.pid, ME, f"/opt/x/{RUN} madeup-tunnel"),
        (stranger.pid, ME, f"{RUN} someone-elses"),
    )
    result = machine.run(MANAGE, "stop")
    assert result.returncode == 0, result.stdout + result.stderr
    assert stack.wait(5) and tunnel.wait(5)
    assert _alive(stranger)


def test_a_pid_recorded_at_launch_settles_a_process_with_a_vaguer_command(machine, child):
    one, stranger = child(), child()
    rows = [
        (one.pid, ME, "/x/Python ./venv/bin/sovereign-sse"),
        (stranger.pid, ME, "/x/Python ./venv/bin/sovereign-sse"),
    ]
    machine.processes(*rows)
    (machine.home / ".sovereign" / "stack.pid").write_text(f"{one.pid}\n")
    machine.run(MANAGE, "stop")
    assert one.wait(5)
    assert _alive(stranger)


def test_a_recorded_pid_that_is_now_something_else_is_not_signalled(machine, child):
    one = child()
    machine.processes((one.pid, ME, "/usr/bin/some-editor notes.txt"))
    (machine.home / ".sovereign" / "stack.pid").write_text(f"{one.pid}\n")
    assert machine.run(MANAGE, "stop").returncode == 0
    assert _alive(one)


def test_a_signal_that_fails_does_not_end_the_script(machine):
    # 99990001 is above any real process number, so the signal itself must fail.
    machine.processes((99990001, ME, f"{machine.clone}/venv/bin/sovereign-sse"))
    result = machine.run(MANAGE, "stop")
    assert "process 99990001 could not be stopped" in result.stdout
    assert "Tunnel not running" in result.stdout
    assert "SOVEREIGN STACK STATUS" in result.stdout


def test_monitor_signals_nothing_through_an_unsure_restart(machine, child):
    one, two = child(), child()
    ours = f"/made/up/Python {machine.clone}/venv/bin/sovereign-sse"
    machine.processes((one.pid, ME, ours), (two.pid, ME, ours))
    result = machine.run(MONITOR, "77")  # nothing answers, so it asks for a restart
    assert "SSE server unhealthy - restarting" in result.stdout
    assert _alive(one, two)
    assert machine.calls("sovereign-sse") == []


# ── monitor: one round, then the fake sleep of 77 ends its endless loop ──────


def test_monitor_outlives_a_stack_that_is_down(machine):
    result = machine.run(MONITOR, "77")
    assert result.returncode == 3, result.stdout + result.stderr
    assert "SSE server down - restarting" in result.stdout
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=right"]
    assert "sleep 77" in machine.calls("sleep")


def test_monitor_outlives_a_start_that_is_refused(machine):
    machine.settings_file.unlink()
    result = machine.run(MONITOR, "77")
    assert result.returncode == 3, result.stdout + result.stderr
    assert "SSE server restart failed" in result.stdout


def test_monitor_restarts_the_owners_tunnel(machine):
    machine.tunnel_config()
    machine.mark("up-3434", "up-8100")
    machine.processes(STACK_ROW)
    machine.run(MONITOR, "77")
    assert machine.calls("cloudflared") == [
        "cloudflared tunnel --metrics 127.0.0.1:20241 run madeup-tunnel"
    ]


@pytest.mark.parametrize("config", [True, False])
def test_monitor_does_not_start_a_tunnel_twice_or_without_a_config(machine, config):
    machine.mark("up-3434")
    rows = [STACK_ROW]
    if config:
        machine.tunnel_config()
        rows.append(TUNNEL_ROW)
    machine.processes(*rows)
    result = machine.run(MONITOR, "77")
    assert machine.calls("cloudflared") == []
    assert "SSE: 99990001" in result.stdout


# ── The retired tunnel script ────────────────────────────────────────────────


def test_the_retired_script_points_on_fails_and_does_nothing(machine):
    result = machine.run(RETIRED, "--token", "madeup")
    assert result.returncode != 0
    assert "retired on 2026-12-22" in result.stdout
    assert "Reach it from anywhere" in result.stdout
    assert "start_always_on.sh" in result.stdout
    assert not (machine.state / "calls").exists()
    assert not (machine.home / ".cloudflared").exists()
    code = [
        line
        for line in (REPO / RETIRED).read_text().splitlines()
        if line and not line.startswith(("#", "echo "))
    ]
    assert code == ["exit 1"]
