"""A made-up machine for testing the owner's shell scripts.

The scripts are copied into a temporary clone, run with HOME in a temporary folder,
and see only fake versions of every program that could reach a real service: the
Stack, the bridge, cloudflared, curl, lsof, ps, pgrep, launchctl and the rest. Each
fake writes its name and arguments to one call log. No port is opened and no process
outside the temporary clone is looked at, started or stopped.

PATH is the fakes and then /usr/bin and /bin only, so a cloudflared installed on the
machine running the tests is never found.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASH = "/bin/bash"
KEY = "madeup0key0madeup0key0madeup"
TOPIC = "madeup-topic-7q"
# What the fake lsof answers for a service a test marks as already running.
MADE_UP_PIDS = {"up-3434": "99990001\n", "up-8100": "99990002\n"}
ADDRESS = "https://stack.example"
SETTING_NAMES = {
    "BRIDGE_TOKEN",
    "PUBLIC_BASE_URL",
    "NTFY_TOPIC",
    "ARRIVAL_DECIDE_SECRET",
    "A_SETTING_ADDED_LATER",
}

HEARTBEAT_OK = '{"status":"ok","stack_time":"made up","tools_summary":{}}'
CALL_OK = '{"ok":true,"result":"made up","stack_time":"made up"}'

# Each fake knows its state folder by itself, because the scripts start some
# programs with an environment of their own choosing. It records the names in that
# environment, never the values.
_LOG = """FAKE_STATE='{state}'
printf "%s\\n" "{name} $*" >> "$FAKE_STATE/calls"
env | sed -n 's/^\\([A-Za-z_][A-Za-z0-9_]*\\)=.*/\\1/p' >> "$FAKE_STATE/environment-of-{name}"
"""

_FAKES = {
    "lsof": """
case "$*" in
  *:3434*) [ -e "$FAKE_STATE/up-3434" ] && { cat "$FAKE_STATE/up-3434"; exit 0; }; exit 1 ;;
  *:8100*) [ -e "$FAKE_STATE/up-8100" ] && { cat "$FAKE_STATE/up-8100"; exit 0; }; exit 1 ;;
esac
exit 1
""",
    "curl": """
case "$*" in *"-K -"*) cat >> "$FAKE_STATE/curl_stdin" ;; esac
case "$*" in
  *127.0.0.1:3434/ | *127.0.0.1:8100/)
    url="$*"; port="${url##*:}"; port="${port%/}"
    [ -e "$FAKE_STATE/up-$port" ] || [ -e "$FAKE_STATE/hidden-$port" ] || exit 7 ;;
  *:3434/health*)
    [ -e "$FAKE_STATE/up-3434" ] || exit 7
    if [ -e "$FAKE_STATE/stack_body" ]; then cat "$FAKE_STATE/stack_body"
    else echo '{"status":"healthy","service":"sovereign-stack-sse"}'; fi ;;
  *:8100/api/heartbeat*)
    [ -e "$FAKE_STATE/up-8100" ] || exit 7
    cat "$FAKE_STATE/heartbeat_body" ;;
  *:8100/api/call*)
    [ -e "$FAKE_STATE/up-8100" ] || exit 7
    cat "$FAKE_STATE/call_body" ;;
  *https://stack.example/health*)
    [ -e "$FAKE_STATE/public-up" ] || exit 6
    echo '{"status":"healthy","service":"sovereign-stack-sse"}' ;;
  *) exit 6 ;;
esac
""",
    "cloudflared": """
[ -e "$FAKE_STATE/swap-on-tunnel-start" ] && echo 99990009 > "$FAKE_STATE/up-8100"
[ -e "$FAKE_STATE/tunnel-dies" ] && exit 1
echo "$$ $(id -u) cloudflared $*" >> "$FAKE_STATE/ps"
[ -e "$FAKE_STATE/stays-up" ] && exec /bin/sleep 25
exit 0
""",
    # Only the processes a test put there, as "pid uid command". `kill` is a shell
    # builtin that no fake can replace, so a pid in this list is either made up
    # (above any real one) or a child the test started itself.
    "ps": """
for pid in "$@"; do :; done
case "$*" in
  *"pid=,uid=,command="*) cat "$FAKE_STATE/ps" 2>/dev/null ;;
  *"uid="*) cat "$FAKE_STATE/uid" 2>/dev/null || id -u ;;
  *"command="*99990001) cat "$FAKE_STATE/command-3434" ;;
  *"command="*99990002) cat "$FAKE_STATE/command-8100" ;;
  *"command="*) cat "$FAKE_STATE/command-of-$pid" 2>/dev/null || exit 1 ;;
esac
exit 0
""",
    # Short, so a service started in the background has had time to write its mark.
    # A sleep of exactly 77 seconds fails, which is how the endless loop in
    # scripts/monitor is ended after one round.
    "sleep": '[ "$1" = 77 ] && exit 3\n/bin/sleep 0.2\n',
    "pkill": "exit 1\n",
    "killall": "exit 1\n",
    "sudo": "exit 1\n",
    "launchctl": "exit 1\n",
    "brew": "exit 1\n",
}

_FAKE_STACK = """#!/bin/sh
printf 'sovereign-sse key=%s address=%s\\n' \\
  "$([ "$BRIDGE_TOKEN" = "$FAKE_KEY" ] && echo right || echo wrong)" \\
  "$([ "$PUBLIC_BASE_URL" = "https://stack.example" ] && echo right || echo unset)" \\
  >> "$FAKE_STATE/calls"
umask > "$FAKE_STATE/umask"
echo "/made/up/python $0" > "$FAKE_STATE/command-of-$$"
cat "$FAKE_STATE/port-taken" 2>/dev/null > "$FAKE_STATE/up-3434" || echo $$ > "$FAKE_STATE/up-3434"
[ -e "$FAKE_STATE/stays-up" ] && exec /bin/sleep 25
exit 0
"""

_FAKE_PYTHON = """#!/bin/sh
printf 'python %s in %s\\n' "$*" "$(basename "$PWD")" >> "$FAKE_STATE/calls"
case "$*" in
  -c*) [ -e "$FAKE_STATE/no-fastapi" ] && exit 1; exit 0 ;;
  *bridge.py*)
    echo "/made/up/python $*" > "$FAKE_STATE/command-of-$$"
    cat "$FAKE_STATE/bridge-port-taken" 2>/dev/null > "$FAKE_STATE/up-8100" ||
      echo $$ > "$FAKE_STATE/up-8100"
    [ -e "$FAKE_STATE/stays-up" ] && exec /bin/sleep 25 ;;
esac
exit 0
"""


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


class Machine:
    """A temporary clone, a temporary home and a folder of fakes."""

    def __init__(self, root: Path):
        self.home = root / "home"
        self.state = root / "state"
        self.shims = root / "shims"
        self.clone = root / "clone"
        for folder in (self.home, self.state, self.shims, self.clone / "bridge"):
            folder.mkdir(parents=True)
        for name, body in _FAKES.items():
            _executable(
                self.shims / name, "#!/bin/sh\n" + _LOG.format(name=name, state=self.state) + body
            )
        _executable(self.clone / "venv/bin/sovereign-sse", _FAKE_STACK)
        _executable(self.clone / "venv/bin/python", _FAKE_PYTHON)
        # What setup.sh leaves behind: an activate script and the record's folder.
        _executable(self.clone / "venv/bin/activate", f'PATH="{self.clone}/venv/bin:$PATH"\n')
        (self.home / ".sovereign").mkdir()
        shutil.copytree(REPO / "scripts", self.clone / "scripts")
        shutil.copy2(REPO / "start_always_on.sh", self.clone / "start_always_on.sh")
        (self.state / "heartbeat_body").write_text(HEARTBEAT_OK)
        (self.state / "call_body").write_text(CALL_OK)
        (self.state / "command-3434").write_text("/made/up/venv/bin/sovereign-sse\n")
        (self.state / "command-8100").write_text("/made/up/python bridge.py\n")

    @property
    def settings_file(self) -> Path:
        return self.home / ".config" / "sovereign-bridge.env"

    def settings(self, text: str | None = None, mode: int = 0o600) -> None:
        if text is None:
            text = f"BRIDGE_TOKEN={KEY}\nPUBLIC_BASE_URL={ADDRESS}\nNTFY_TOPIC={TOPIC}\n"
            text += "ARRIVAL_DECIDE_SECRET=madeup-4k\nA_SETTING_ADDED_LATER=madeup\n"
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.settings_file.write_text(text)
        self.settings_file.chmod(mode)

    def tunnel_config(self, text: str | None = None) -> Path:
        path = self.home / ".cloudflared" / "config.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            text
            or (
                "tunnel: madeup-tunnel\n"
                "ingress:\n"
                "  - hostname: stack.example\n    path: ^/api/\n    service: http://127.0.0.1:8100\n"
                "  - hostname: stack.example\n    service: http://127.0.0.1:3434\n"
                "  - service: http_status:404\n"
            )
        )
        return path

    def mark(self, *names: str) -> None:
        for name in names:
            (self.state / name).write_text(MADE_UP_PIDS.get(name, ""))

    def remove(self, *names: str) -> None:
        for name in names:
            (self.shims / name).unlink()

    def run(self, script: str, *args: str, stdin: str = "", env: dict | None = None, cwd=None):
        full = {
            "PATH": f"{self.shims}:/usr/bin:/bin",
            "HOME": str(self.home),
            "FAKE_STATE": str(self.state),
            "FAKE_KEY": KEY,
            "LANG": "en_US.UTF-8",
        }
        full.update(env or {})
        return subprocess.run(
            [BASH, str(self.clone / script), *args],
            env=full,
            cwd=cwd or self.clone,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def calls(self, name: str) -> list[str]:
        log = self.state / "calls"
        lines = log.read_text().splitlines() if log.exists() else []
        return [line for line in lines if line == name or line.startswith(name + " ")]

    def names_given_to(self, name: str) -> set[str]:
        """The names in the environment of every run of one fake program."""
        return set((self.state / f"environment-of-{name}").read_text().split())

    def processes(self, *rows: tuple[int, int, str]) -> None:
        """What the fake ps answers: (pid, uid, command) for each process."""
        (self.state / "ps").write_text("".join(f"{p} {u} {c}\n" for p, u, c in rows))

    def everything_written(self) -> str:
        """Every word the fakes were called with, plus every log the scripts wrote."""
        parts = [self.state / "calls", *(self.home / ".sovereign").glob("*.log")]
        return "\n".join(p.read_text() for p in parts if p.exists())
