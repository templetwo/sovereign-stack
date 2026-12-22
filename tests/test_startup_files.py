"""The three launchd templates that bring the Stack back at login, and the wrappers
they run (2026-12-22). Nothing here loads a job.
"""

from __future__ import annotations

import plistlib
import re
import shutil
import subprocess

import pytest

from sovereign_stack import connectivity
from tests._script_fakes import BASH, KEY, REPO, Machine

SCRIPTS = REPO / "scripts"
JOBS = {
    "sse": "com.templetwo.sovereign-sse",
    "bridge": "com.templetwo.sovereign-bridge",
    "tunnel": "com.templetwo.cloudflared-tunnel",
}
MADE_UP = {
    "<YOUR-HOME>": "/made up/home",
    "<YOUR-CLONE>": "/made up/home/clone",
    "<CLOUDFLARED>": "/made up/bin/cloudflared",
}


def _filled(label: str) -> bytes:
    text = (SCRIPTS / f"{label}.plist.template").read_text()
    for placeholder, value in MADE_UP.items():
        text = text.replace(placeholder, value)
    return text.encode()


def _job(name: str) -> dict:
    return plistlib.loads(_filled(JOBS[name]))


@pytest.mark.parametrize("name", JOBS)
def test_a_filled_template_is_a_job_the_health_tools_look_for(name):
    job = _job(name)
    looked_for = {e.name: e.label for e in connectivity.ENDPOINTS}
    assert job["Label"] == JOBS[name] == looked_for[name]
    assert job["RunAtLoad"] is True and job["KeepAlive"] is True
    assert job["Umask"] == 0o077
    for value in (*job["ProgramArguments"], job["StandardOutPath"], job["StandardErrorPath"]):
        assert "<" not in value


@pytest.mark.parametrize("name", JOBS)
def test_a_template_holds_no_real_path_and_no_setting(name):
    text = (SCRIPTS / f"{JOBS[name]}.plist.template").read_text()
    assert "/Users/" not in text
    assert "EnvironmentVariables" not in text
    assert set(re.findall(r"<[A-Z][A-Z-]+>", text)) <= set(MADE_UP)


@pytest.mark.skipif(shutil.which("plutil") is None, reason="plutil is a macOS tool")
@pytest.mark.parametrize("name", JOBS)
def test_plutil_accepts_a_filled_template(name, tmp_path):
    filled = tmp_path / "job.plist"
    filled.write_bytes(_filled(JOBS[name]))
    done = subprocess.run(["plutil", "-lint", str(filled)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout


def test_each_job_runs_the_right_program():
    clone = MADE_UP["<YOUR-CLONE>"]
    assert _job("sse")["ProgramArguments"] == [BASH, f"{clone}/scripts/start_stack.sh"]
    assert (SCRIPTS / "start_stack.sh").exists()
    assert _job("bridge")["ProgramArguments"] == [BASH, f"{clone}/scripts/start_bridge.sh"]
    assert (SCRIPTS / "start_bridge.sh").exists()
    tunnel = _job("tunnel")["ProgramArguments"]
    assert tunnel == [BASH, f"{clone}/scripts/start_tunnel.sh", MADE_UP["<CLOUDFLARED>"]]
    assert (SCRIPTS / "start_tunnel.sh").exists()
    endpoint = next(e for e in connectivity.ENDPOINTS if e.name == "tunnel")
    assert "127.0.0.1:20241" in endpoint.health_url


def test_the_readme_fills_every_placeholder_a_template_has():
    readme = (SCRIPTS / "README.md").read_text()
    for placeholder in MADE_UP:
        assert f"s#{placeholder}#" in readme


# ── The two wrappers that load the settings ──────────────────────────────────

WRAPPERS = ["scripts/start_stack.sh", "scripts/start_bridge.sh"]


def _started(machine) -> list[str]:
    return machine.calls("sovereign-sse") + machine.calls("python")


@pytest.mark.parametrize("wrapper", [*WRAPPERS, "scripts/start_tunnel.sh"])
def test_the_wrapper_parses(wrapper):
    done = subprocess.run([BASH, "-n", str(REPO / wrapper)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_wrappers_start_their_service_with_the_settings(tmp_path):
    machine = Machine(tmp_path)
    machine.settings()
    said = ""
    for wrapper in WRAPPERS:
        result = machine.run(wrapper, cwd=machine.home)
        assert result.returncode == 0, result.stdout + result.stderr
        said += result.stdout + result.stderr
    assert machine.calls("sovereign-sse") == ["sovereign-sse key=right address=right"]
    assert machine.calls("python") == [f"python {machine.clone}/bridge/bridge.py in bridge"]
    assert KEY not in said


@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("fault", ["missing", "open to others", "no key"])
def test_a_wrapper_starts_nothing_without_a_key(tmp_path, wrapper, fault):
    machine = Machine(tmp_path)
    if fault == "open to others":
        machine.settings(mode=0o644)
    elif fault == "no key":
        machine.settings("PUBLIC_BASE_URL=https://stack.example\n")
    result = machine.run(wrapper)
    assert result.returncode == 1
    assert "settings file" in result.stderr
    assert _started(machine) == []


@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("port", ["3434", "8100"])
@pytest.mark.parametrize("fault", ["another program", "no owner in sight"])
def test_a_wrapper_starts_nothing_beside_a_port_in_doubt(tmp_path, wrapper, port, fault):
    # The settings file is missing on purpose. Loading it would say so, so its
    # silence shows that the settings were never reached.
    machine = Machine(tmp_path)
    if fault == "another program":
        machine.mark(f"up-{port}")
        (machine.state / f"command-{port}").write_text("/usr/bin/nc -l\n")
    else:
        machine.mark(f"hidden-{port}")
    result = machine.run(wrapper)
    assert result.returncode != 0
    assert f"port {port}" in result.stderr.lower()
    assert "settings file" not in result.stderr
    assert _started(machine) == []


@pytest.mark.parametrize("wrapper", WRAPPERS)
def test_a_wrapper_starts_beside_the_owners_other_service(tmp_path, wrapper):
    machine = Machine(tmp_path)
    machine.settings()
    machine.mark("up-3434" if "bridge" in wrapper else "up-8100")
    assert machine.run(wrapper).returncode == 0
    assert len(_started(machine)) == 1


# ── The tunnel's wrapper ─────────────────────────────────────────────────────


@pytest.fixture
def tunnel_machine(tmp_path):
    """As launchd sees it: cloudflared is in a folder that is not on PATH."""
    machine = Machine(tmp_path)
    machine.settings()
    machine.tunnel_config()
    folder = tmp_path / "brew"
    folder.mkdir()
    (machine.shims / "cloudflared").rename(folder / "cloudflared")
    machine.cloudflared = str(folder / "cloudflared")
    return machine


def _run_the_tunnel(machine):
    return machine.run(
        "scripts/start_tunnel.sh",
        machine.cloudflared,
        cwd=machine.home,
        env={"BRIDGE_TOKEN": "left over in the shell"},
    )


@pytest.mark.parametrize("port", ["3434", "8100"])
@pytest.mark.parametrize("fault", ["another program", "no owner in sight", "nothing there"])
def test_the_tunnel_wrapper_starts_nothing_beside_a_port_in_doubt(tunnel_machine, port, fault):
    tunnel_machine.mark("up-8100" if port == "3434" else "up-3434")
    if fault == "another program":
        tunnel_machine.mark(f"up-{port}")
        (tunnel_machine.state / f"command-{port}").write_text("/usr/bin/nc -l\n")
    elif fault == "no owner in sight":
        tunnel_machine.mark(f"hidden-{port}")
    result = _run_the_tunnel(tunnel_machine)
    assert result.returncode != 0
    assert f"port {port} is not held by your own" in result.stderr
    assert tunnel_machine.calls("cloudflared") == []


def test_the_tunnel_wrapper_becomes_the_tunnel_with_home_and_path_only(tunnel_machine):
    tunnel_machine.mark("up-3434", "up-8100", "tunnel-dies")
    result = _run_the_tunnel(tunnel_machine)
    # The fake tunnel ends with 1, and launchd must see that: a tunnel left in the
    # background would have given 0.
    assert result.returncode == 1, result.stderr
    assert "not started" not in result.stderr
    assert tunnel_machine.calls("cloudflared") == [
        "cloudflared tunnel --metrics 127.0.0.1:20241 run madeup-tunnel"
    ]
    given = tunnel_machine.names_given_to("cloudflared")
    # FAKE_STATE, PWD, SHLVL, OLDPWD and _ are what the fake's own shell can add.
    assert given - {"FAKE_STATE", "PWD", "SHLVL", "OLDPWD", "_"} == {"HOME", "PATH"}


@pytest.mark.parametrize("fault", ["no tunnel named", "no such program"])
def test_the_tunnel_wrapper_says_what_is_missing(tunnel_machine, fault):
    tunnel_machine.mark("up-3434", "up-8100")
    if fault == "no tunnel named":
        tunnel_machine.tunnel_config("ingress:\n  - service: http_status:404\n")
    else:
        tunnel_machine.cloudflared += "-gone"
    result = _run_the_tunnel(tunnel_machine)
    assert result.returncode == 1
    assert "The tunnel was not started" in result.stderr
    assert tunnel_machine.calls("cloudflared") == []
