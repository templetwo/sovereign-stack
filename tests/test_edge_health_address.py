"""The health check tests the owner's own public address, or says none is set
(2026-12-22).

The address is read when the module is loaded, so each case starts a fresh
Python. The probe and launchctl are stubbed: no network, no service touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

ASK = """
import json
from sovereign_stack import connectivity as c, connectivity_cli, connectivity_tools

probed = []
def probe(url, timeout=2.0):
    probed.append(url)
    body = '{"status":"ok","readyConnections":4} healthy'
    return {"http_status": 200, "body": body, "error": None}
c._http_probe = probe
c._launchctl_print_text = lambda label: "state = running"
edge = c.check_status(c.get_endpoint("edge"))
others = [c.EndpointStatus(name="sse", label=None, kind="always_on", status=c.STATUS_OK)]
print("ASK" + json.dumps({
    "probed": probed,
    "edge": edge.to_dict(),
    "overall": c.aggregate([*others, edge])["overall"],
    "cli": connectivity_cli._format_status_row(edge),
    "tool": connectivity_tools._format_pretty(c.aggregate([edge])),
}))
"""


def _edge(home: Path, **settings) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "PUBLIC_BASE_URL"}
    env.update(
        HOME=str(home),
        SOVEREIGN_ROOT=str(home / ".sovereign"),
        PYTHONPATH=str(REPO / "src"),
        **settings,
    )
    done = subprocess.run(
        [sys.executable, "-c", ASK],
        env=env,
        cwd=str(home),
        capture_output=True,
        text=True,
        timeout=120,  # one import takes a second or two; a hang fails the test
        check=False,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("ASK")]
    assert lines, done.stderr[-2000:]
    return json.loads(lines[-1][len("ASK") :])


def test_the_owners_own_address_is_tested(tmp_path):
    answer = _edge(tmp_path, PUBLIC_BASE_URL="https://stack.example/")
    assert answer["probed"] == ["https://stack.example/api/heartbeat"]
    assert answer["edge"]["status"] == "ok"


def test_with_no_address_nothing_is_probed_and_the_row_says_so(tmp_path):
    answer = _edge(tmp_path)
    assert answer["probed"] == []
    assert answer["edge"]["status"] == "not_set"
    assert answer["edge"]["http_ok"] is None
    assert "no public address is set" in answer["edge"]["notes"][0]


def test_no_address_is_neither_a_failure_nor_a_pass(tmp_path):
    answer = _edge(tmp_path)
    assert answer["overall"] == "ok", "a Stack used only at home is not degraded"
    for shown in (answer["cli"], answer["tool"]):
        row = next(line for line in shown.splitlines() if "edge" in line)
        assert row.strip().startswith("- edge")
        assert "NOT_SET" in row
        assert "no public address is set" in row
