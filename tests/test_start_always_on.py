"""start_always_on.sh starts both services with the owner's key, offers only a named
tunnel, shows no setting's value, and says what it could not check (2026-12-22).

Everything it calls is a fake on a made-up machine: see _script_fakes.py.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from tests._script_fakes import BASH, KEY, REPO, SETTING_NAMES, TOPIC, Machine

SCRIPT = "start_always_on.sh"

pytestmark = pytest.mark.skipif(not Path(BASH).exists(), reason="needs /bin/bash")


@pytest.fixture
def machine(tmp_path):
    m = Machine(tmp_path)
    m.settings()
    return m


def _said(result) -> str:
    return result.stdout + result.stderr


def _claims_nothing_about_reach(text: str) -> None:
    lowered = text.lower()
    for word in ("ready", "accessible", "working", "quick tunnel", "trycloudflare", "--url"):
        assert not re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered), word


@pytest.mark.parametrize("name", [SCRIPT, "scripts/owner_settings.sh"])
def test_the_script_parses(name):
    done = subprocess.run([BASH, "-n", str(REPO / name)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_both_services_start_and_the_stack_has_the_key(machine):
    machine.tunnel_config()
    result = machine.run(SCRIPT, stdin="n\n")
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=right"]
    assert machine.calls("python")[-1] == f"python {machine.clone}/bridge/bridge.py in bridge"
    assert result.returncode == 0, _said(result)


def test_it_can_be_run_from_any_folder(machine):
    assert machine.run(SCRIPT, cwd=machine.home).returncode == 0


def test_the_first_words_say_what_reaching_it_from_outside_needs(machine):
    out = machine.run(SCRIPT).stdout
    needs = out[: out.index("Settings loaded")]
    for need in ("cloudflared program", "Cloudflare account", "domain name"):
        assert need in needs


def test_no_value_is_shown_logged_or_put_on_a_command_line(machine):
    machine.tunnel_config()
    result = machine.run(SCRIPT, stdin="y\n")
    shown = _said(result) + machine.everything_written()
    for value in (KEY, TOPIC):
        assert value not in shown
    assert f"Bearer {KEY}" in (machine.state / "curl_stdin").read_text()


def test_what_is_already_running_is_left_alone(machine):
    machine.mark("up-3434", "up-8100")
    result = machine.run(SCRIPT)
    assert result.returncode == 0, _said(result)
    assert machine.calls("sovereign-sse") == []
    assert not [c for c in machine.calls("python") if "bridge.py" in c]
    assert result.stdout.count("already running. Left alone.") == 2
    assert "keeps the settings it was started with" in result.stdout


def test_one_already_running_does_not_stop_the_other_from_starting(machine):
    machine.mark("up-3434")
    assert machine.run(SCRIPT).returncode == 0
    assert machine.calls("sovereign-sse") == []
    assert [c for c in machine.calls("python") if "bridge.py" in c]


def test_the_script_can_signal_only_its_own_children():
    code = [
        line
        for line in (REPO / SCRIPT).read_text().splitlines()
        if not line.lstrip().startswith(("#", "echo"))
    ]
    for word in ("pkill", "killall", "launchctl", "sudo", "stop_service"):
        assert not [line for line in code if word in line.split()], word
    kills = [i for i, line in enumerate(code) if "kill" in line.split()]
    assert len(kills) == 1
    assert 'jobs -rp | grep -qx "$pid"' in code[kills[0] - 1]


# ── The key goes only to the program it is for ───────────────────────────────


def _nothing_started_and_no_key_sent(machine, result) -> None:
    assert result.returncode != 0
    assert "Nothing was started. Your key was NOT sent anywhere." in result.stdout
    assert not (machine.state / "curl_stdin").exists()
    assert machine.calls("sovereign-sse") == []
    assert not [c for c in machine.calls("python") if "bridge.py" in c]
    assert machine.calls("cloudflared") == []


@pytest.mark.parametrize("port", ["3434", "8100"])
@pytest.mark.parametrize("fault", ["another user", "another program", "no program", "a second one"])
def test_a_port_held_by_something_else_stops_everything_first(machine, port, fault):
    machine.tunnel_config()
    machine.mark(f"up-{port}")
    if fault == "another user":
        (machine.state / "uid").write_text("99999\n")
    elif fault == "another program":
        (machine.state / f"command-{port}").write_text("/usr/bin/nc -l not-sovereign-sse.x\n")
    elif fault == "no program":
        (machine.state / f"command-{port}").write_text("")
    else:
        with (machine.state / f"up-{port}").open("a") as f:
            f.write("99990009\n")
    result = machine.run(SCRIPT, stdin="y\n")
    _nothing_started_and_no_key_sent(machine, result)
    assert f"Port {port} is held by" in result.stderr


@pytest.mark.parametrize("port", ["3434", "8100"])
def test_a_port_that_answers_with_no_owner_in_sight_stops_everything_first(machine, port):
    machine.mark(f"hidden-{port}")
    result = machine.run(SCRIPT)
    _nothing_started_and_no_key_sent(machine, result)
    assert f"Something answers on port {port}" in result.stderr


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _gone(pid: int) -> bool:
    for _ in range(50):
        if not _is_running(pid):
            return True
        time.sleep(0.1)
    return False


def _recorded(machine, name: str) -> int:
    return int((machine.home / ".sovereign" / f"{name}.pid").read_text())


def test_a_failed_check_stops_the_stack_this_run_started(machine):
    machine.mark("stays-up")
    (machine.state / "bridge-port-taken").write_text("99990009\n")
    result = machine.run(SCRIPT)
    assert result.returncode != 0
    assert "key was NOT sent" in result.stdout
    assert not (machine.state / "curl_stdin").exists()
    assert "Stopped the bridge that this run had started" in result.stdout
    assert "Stopped the Stack that this run had started" in result.stdout
    assert "because port 8100 could not be confirmed to be your bridge" in result.stdout
    assert _gone(_recorded(machine, "stack"))


def test_a_failed_check_leaves_alone_what_was_already_running(machine):
    with subprocess.Popen(["/bin/sleep", "30"]) as mine:
        try:
            machine.mark("stays-up")
            (machine.state / "up-3434").write_text(f"{mine.pid}\n")
            (machine.state / f"command-of-{mine.pid}").write_text(
                "python /x/venv/bin/sovereign-sse\n"
            )
            (machine.state / "bridge-port-taken").write_text("99990009\n")
            result = machine.run(SCRIPT)
            assert result.returncode != 0
            assert "Port 3434: your Stack is already running" in result.stdout
            assert "Stopped the bridge that this run had started" in result.stdout
            assert "Stopped the Stack" not in result.stdout
            assert mine.poll() is None
        finally:
            mine.kill()


def test_a_listener_swapped_while_the_question_waits_gets_no_key(machine):
    machine.tunnel_config()
    machine.mark("up-3434", "up-8100", "swap-on-tunnel-start", "stays-up")
    result = machine.run(SCRIPT, stdin="y\n")
    assert result.returncode != 0
    assert "key was NOT sent" in result.stdout
    assert not (machine.state / "curl_stdin").exists()
    assert "Stopped the tunnel that this run had started" in result.stdout
    assert "Stopped the Stack" not in result.stdout
    assert _gone(_recorded(machine, "tunnel"))


def test_a_port_taken_while_the_question_waits_keeps_the_tunnel_down(machine):
    machine.tunnel_config()
    machine.mark("stays-up")
    env = {
        "PATH": f"{machine.shims}:/usr/bin:/bin",
        "HOME": str(machine.home),
        "FAKE_STATE": str(machine.state),
        "FAKE_KEY": KEY,
    }
    with subprocess.Popen(
        [BASH, str(machine.clone / SCRIPT)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as run:
        said = ""
        while "the only locks" not in said:
            line = run.stdout.readline()
            assert line, said
            said += line
        (machine.state / "up-8100").write_text("99990009\n")
        said += run.communicate("y\n", timeout=60)[0]
    assert run.returncode != 0
    assert machine.calls("cloudflared") == []
    assert "Stopped the Stack that this run had started" in said
    assert not (machine.state / "curl_stdin").exists()


def test_the_tunnel_is_given_home_and_path_and_nothing_else(machine):
    machine.tunnel_config()
    machine.run(SCRIPT, stdin="y\n", env={"BRIDGE_TOKEN": "left over in the shell"})
    given = machine.names_given_to("cloudflared")
    assert not given & SETTING_NAMES
    # FAKE_STATE, PWD, SHLVL, OLDPWD and _ are what the fake's own shell can add.
    assert given - {"FAKE_STATE", "PWD", "SHLVL", "OLDPWD", "_"} == {"HOME", "PATH"}


def test_no_other_program_is_given_the_settings(machine):
    machine.tunnel_config()
    machine.run(SCRIPT, stdin="y\n")
    for name in ("curl", "lsof", "ps", "sleep"):
        assert not machine.names_given_to(name) & SETTING_NAMES, name


# ── Files and proxies ────────────────────────────────────────────────────────


def _mode(path) -> int:
    return path.stat().st_mode & 0o777


@pytest.mark.parametrize("already_there", [True, False])
def test_the_log_folder_and_logs_are_closed_to_others(machine, already_there):
    folder = machine.home / ".sovereign"
    logs = [folder / f"{name}.log" for name in ("sse", "bridge", "tunnel")]
    if already_there:
        folder.chmod(0o755)
        for log in logs:
            log.write_text("an older line\n")
            log.chmod(0o644)
    else:
        folder.rmdir()
    machine.tunnel_config()
    assert machine.run(SCRIPT, stdin="y\n").returncode == 0
    assert _mode(folder) == 0o700
    assert [_mode(log) for log in logs] == [0o600] * 3
    if already_there:
        assert all("an older line" in log.read_text() for log in logs)


def test_the_services_inherit_the_closed_umask(machine):
    machine.run(SCRIPT)
    assert (machine.state / "umask").read_text().strip() in ("077", "0077")


def test_every_local_call_ignores_curlrc_and_proxies(machine):
    machine.run(SCRIPT)
    calls = machine.calls("curl")
    assert len(calls) >= 4
    for call in calls:
        assert call.startswith("curl -q --noproxy * "), call


def test_a_stack_that_gives_the_wrong_answer_is_not_taken_for_one(machine):
    machine.mark("up-3434")
    (machine.state / "stack_body").write_text("some other web page")
    result = machine.run(SCRIPT)
    assert result.returncode == 1
    assert "did not answer on port 3434" in result.stdout


def test_a_python_too_old_for_the_bridge_stops_before_anything_starts(machine):
    machine.mark("no-fastapi")
    assert "Python 3.11" in _refused(machine, machine.run(SCRIPT))


def test_without_cloudflared_the_stack_still_starts(machine):
    machine.remove("cloudflared")
    result = machine.run(SCRIPT)
    assert result.returncode == 0, _said(result)
    assert "this Mac only" in result.stdout
    _claims_nothing_about_reach(_said(result))


def test_without_a_tunnel_config_it_prints_one_and_writes_nothing(machine):
    result = machine.run(SCRIPT)
    out = result.stdout
    assert result.returncode == 0, _said(result)
    assert not (machine.home / ".cloudflared").exists()
    assert machine.calls("cloudflared") == []
    steps = [
        "cloudflared tunnel login",
        "cloudflared tunnel create",
        "cloudflared tunnel route dns",
        "ingress:",
        "PUBLIC_BASE_URL=",
        "ARRIVAL_DECIDE_SECRET and NTFY_TOPIC",
        "docs/START_YOUR_OWN.md, step 9, part c",
    ]
    places = [out.index(step) for step in steps]
    assert places == sorted(places)
    # The two are named and never given a value here: the guide's command makes them.
    assert "ARRIVAL_DECIDE_SECRET=" not in out and "NTFY_TOPIC=" not in out
    _claims_nothing_about_reach(_said(result))


def test_the_printed_config_sends_api_to_the_bridge_and_the_rest_to_the_stack(machine):
    out = machine.run(SCRIPT).stdout
    block = out[out.index("    tunnel: <") : out.index("The first rule")]
    config = yaml.safe_load(block)
    rules = config["ingress"]
    assert (rules[0]["path"], rules[0]["service"]) == ("^/api/", "http://127.0.0.1:8100")
    assert "path" not in rules[1]
    assert rules[1]["service"] == "http://127.0.0.1:3434"
    assert rules[-1] == {"service": "http_status:404"}
    assert config["tunnel"] == "<TUNNEL-ID>"
    assert "Nobody has run them end to end" in out


@pytest.mark.parametrize("stdin", ["", "n\n", "\n"])
def test_the_tunnel_starts_only_on_a_yes(machine, stdin):
    machine.tunnel_config()
    result = machine.run(SCRIPT, stdin=stdin)
    assert result.returncode == 0, _said(result)
    assert machine.calls("cloudflared") == []


def test_a_yes_starts_the_named_tunnel_where_the_health_tools_look(machine):
    config = machine.tunnel_config()
    before = config.read_bytes()
    result = machine.run(SCRIPT, stdin="y\n")
    assert machine.calls("cloudflared") == [
        "cloudflared tunnel --metrics 127.0.0.1:20241 run madeup-tunnel"
    ]
    assert "20241/ready" in (REPO / "src/sovereign_stack/connectivity.py").read_text()
    assert config.read_bytes() == before
    _claims_nothing_about_reach(_said(result))


def test_a_tunnel_that_stops_again_is_not_called_running(machine):
    machine.tunnel_config()
    machine.mark("tunnel-dies")
    out = machine.run(SCRIPT, stdin="y\n").stdout
    assert "stopped again" in out
    assert "running on this Mac." not in out


def test_a_config_with_one_port_is_not_started(machine):
    machine.tunnel_config("tunnel: madeup\ningress:\n  - service: http://localhost:3434\n")
    result = machine.run(SCRIPT, stdin="y\n")
    assert machine.calls("cloudflared") == []
    assert "both ports" in result.stdout


def test_the_last_lines_say_what_was_and_was_not_checked(machine):
    machine.tunnel_config()
    machine.processes((99990003, os.getuid(), "cloudflared tunnel run madeup-tunnel"))
    result = machine.run(SCRIPT)
    end = result.stdout[result.stdout.index("Checked just now") :]
    assert "yes  the bridge's heartbeat says ok" in end
    assert "yes  one call with your key" in end
    assert "NOT checked" in end
    assert "outside this Mac can reach your Stack" in end
    assert "/health" in end and "/api/heartbeat" in end
    _claims_nothing_about_reach(_said(result))


@pytest.mark.parametrize(
    ("file", "body"),
    [
        ("call_body", '{"ok":false,"error":"made up: said \\"ok\\": true"}'),
        ("call_body", '{"detail":"Invalid token"}'),
        ("heartbeat_body", '{"status":"degraded","stack_time":"x"}'),
    ],
)
def test_a_failed_check_is_a_failure(machine, file, body):
    (machine.state / file).write_text(body)
    result = machine.run(SCRIPT)
    assert result.returncode == 1
    assert "  NO   " in result.stdout


# ── The settings file ────────────────────────────────────────────────────────


def _refused(machine, result) -> str:
    assert result.returncode == 1
    assert "Nothing was started." in result.stdout
    assert machine.calls("sovereign-sse") == []
    assert not [c for c in machine.calls("python") if "bridge.py" in c]
    return _said(result)


def test_a_missing_settings_file_is_refused(machine):
    machine.settings_file.unlink()
    assert "missing" in _refused(machine, machine.run(SCRIPT))


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o620, 0o610])
def test_a_settings_file_others_can_open_is_refused(machine, mode):
    machine.settings(mode=mode)
    said = _refused(machine, machine.run(SCRIPT))
    assert "chmod 600" in said
    assert KEY not in said


@pytest.mark.parametrize("text", ["PUBLIC_BASE_URL=https://stack.example\n", "BRIDGE_TOKEN=\n"])
def test_a_file_with_no_key_is_refused_even_if_the_shell_has_one(machine, text):
    machine.settings(text)
    result = machine.run(SCRIPT, env={"BRIDGE_TOKEN": KEY})
    assert "no BRIDGE_TOKEN" in _refused(machine, result)


@pytest.mark.parametrize("written", [f'"{KEY}"', f"'{KEY}'", f"  {KEY}  ", f"{KEY}\r"])
def test_the_key_is_read_the_way_the_bridge_reads_it(machine, written):
    machine.settings(f"# a note\n\nBRIDGE_TOKEN={written}\n")
    machine.run(SCRIPT)
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=unset"]


def test_the_last_line_counts_without_a_newline(machine):
    machine.settings(f"BRIDGE_TOKEN={KEY}")
    machine.run(SCRIPT)
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=unset"]


def test_the_file_is_read_and_never_run(machine, tmp_path):
    trap = tmp_path / "ran"
    machine.settings(f"BRIDGE_TOKEN={KEY}\ntouch {trap}\nPUBLIC_BASE_URL=$(touch {trap})\n")
    said = _said(machine.run(SCRIPT))
    assert not trap.exists()
    assert "line 2 is not NAME=value" in said
    assert "touch" not in said


# ── The old faults, on the text (the old script is never run) ────────────────


def test_the_quick_tunnel_is_not_offered():
    text = (REPO / SCRIPT).read_text()
    assert "tunnel --url" not in text
    assert "Always-On Access Ready" not in text
