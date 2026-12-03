"""scripts/post_deploy_checks.py on made-up roots only (2026-12-02).

The script is run as a program, as the owner's main seat runs it, with HOME
and SOVEREIGN_ROOT both set to a made-up folder (never a cleaned environment:
with no HOME, Path.home() falls back to the password database, which is the
real record). Every root is shaped to pass or to fail one check; every made-up
word is checked absent from the output, and the tree is hashed before and
after to show the script wrote nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _phase4_fixture as fx  # noqa: E402

WT = Path(__file__).resolve().parent.parent
SCRIPT = WT / "scripts" / "post_deploy_checks.py"

SEAT = "made-up-seat-quokka"
NOTE = "MADE-UP-PROPOSAL-WORDS-NUMBAT nobody should ever print"
BAD_ID = "2026-07-02_fixture-distill"


def _proposal(queue: Path, n: int, *, status: str, tool: str = "propose_insight", seat=SEAT):
    queue.mkdir(parents=True, exist_ok=True)
    doc = {
        "proposal_id": f"{n:08d}-0000-0000-0000-000000000000",
        "timestamp": f"2026-11-0{1 + n % 9}T12:00:00",
        "tool": tool,
        "source_instance": seat,
        "status": status,
        "risk_level": "low",
        "proposed_layer": "hypothesis",
        "arguments": {"content": NOTE, "domain": "made-up-domain-wombat"},
    }
    (queue / f"made-up-proposal-{n}.json").write_text(json.dumps(doc))


def _queues(sov: Path, *, openai=(("pending", 2), ("approved", 1)), grok=(("pending", 3),)):
    n = 0
    for dirname, spec in (("openai_bridge", openai), ("grok_bridge", grok)):
        for status, count in spec:
            for _ in range(count):
                n += 1
                _proposal(sov / dirname / "pending_writes", n, status=status)


def _distillate(sov: Path, *, months: list[str]) -> None:
    ids = fx.plant_close_store(sov)
    shapes = [
        {
            "id": "L10",
            "kind": "learned",
            "title": "a fixture lesson",
            "count": len(months),
            "of": 3,
            "months": months,
            "membership": "exemplars",
            "close_ids": [ids["a1"]],
        }
    ]
    fx.plant_distillate(sov, [ids["a1"]], shapes=shapes, by_month={"2026-06": 1})


def _home(tmp_path: Path, name: str = "home") -> tuple[Path, Path]:
    home = tmp_path / name
    sov = home / ".sovereign"
    fx.build_fixture(sov)
    return home, sov


def _tree(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        h.update(oct(p.lstat().st_mode).encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def _run(home: Path, sov: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["SOVEREIGN_ROOT"] = str(sov)
    env["PYTHONPATH"] = os.pathsep.join([str(WT / "src"), str(WT / "clients")])
    env.pop("PYTEST_CURRENT_TEST", None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(home),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _lines(out: str) -> dict[str, str]:
    return {
        line.split(":", 1)[0].removeprefix("CHECK ").strip(): line
        for line in out.splitlines()
        if line.startswith("CHECK ")
    }


def _no_made_up_words(text: str) -> None:
    for word in (SEAT, "NUMBAT", "wombat", "made-up-proposal"):
        assert word not in text, word


@pytest.fixture
def passing(tmp_path):
    home, sov = _home(tmp_path)
    _queues(sov)
    _distillate(sov, months=["2026-02", "2026-06"])  # read, and refused for landing
    return home, sov


def test_a_root_shaped_to_pass_passes_all_three_and_writes_nothing(passing):
    home, sov = passing
    before = _tree(home)
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert _tree(home) == before
    checks = _lines(proc.stdout)
    assert set(checks) == {
        "census_matches_console",
        "no_seat_name_in_public_block",
        "landed_distillate_reads_and_is_refused",
    }
    assert all(": PASS (" in line for line in checks.values()), out
    census = checks["census_matches_console"]
    assert "grok_bridge: census 3 proposals, 3 pending; console 3, 3" in census
    assert "openai_bridge: census 3 proposals, 2 pending; console 3, 2" in census
    assert "seat names checked: 5 (1 from proposals, 4 fixed); places holding one: 0" in out
    assert "refused for landing (shape L10)" in out
    assert "RESULT: PASS (3 of 3)" in out
    _no_made_up_words(out)


def test_census_fails_when_it_cannot_measure_a_queue_the_console_lists(tmp_path):
    """Pending proposals stamped in the future: the census refuses to age the
    oldest and reports that queue unmeasured, while the console lists them."""
    home, sov = _home(tmp_path)
    _queues(sov)
    _distillate(sov, months=["2026-02", "2026-06"])
    for path in (sov / "grok_bridge" / "pending_writes").glob("*.json"):
        doc = json.loads(path.read_text())
        doc["timestamp"] = "2999-01-01T00:00:00"
        path.write_text(json.dumps(doc))
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    census = _lines(proc.stdout)["census_matches_console"]
    assert ": FAIL (" in census and "grok_bridge: census status unmeasured (ValueError)" in census
    _no_made_up_words(out)


def test_census_fails_when_the_console_reads_another_folder(tmp_path, monkeypatch):
    """Since the connectors follow the Stack's root (31a4fa4) a
    process cannot split them; the comparison is driven in-process instead,
    with a census and a console made up for it."""
    import importlib.util
    import io

    spec = importlib.util.spec_from_file_location("post_deploy_checks", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from sovereign_stack import gate_census

    root = tmp_path / ".sovereign"
    census = {"substrates": {"grok_bridge": {"status": "measured", "total_proposals": 0}}}
    monkeypatch.setattr(gate_census, "measure_gate", lambda now, root=None: census)

    class _Ops:
        def list(self, status):
            return []

    monkeypatch.setattr(mod, "_console_rows", lambda source: (_Ops(), tmp_path / "elsewhere"))
    buf = io.StringIO()
    report = mod.Report(buf)
    mod.check_census(root, report)
    assert report.results == [("census_matches_console", False)]
    assert "grok_bridge: the console reads" in buf.getvalue()


def test_census_fails_when_no_routed_queue_is_on_disk(tmp_path):
    home, sov = _home(tmp_path)
    (sov / "some_connector" / "pending_writes").mkdir(parents=True)
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    census = _lines(proc.stdout)["census_matches_console"]
    assert proc.returncode == 1
    assert ": FAIL (" in census and "nothing was compared" in census


def test_census_fails_when_there_are_no_queues_at_all(tmp_path):
    home, sov = _home(tmp_path)
    proc = _run(home, sov)
    checks = _lines(proc.stdout)
    assert proc.returncode == 1
    assert "could not be measured: FileNotFoundError" in checks["census_matches_console"]
    assert ": FAIL (no census to read" in checks["no_seat_name_in_public_block"]


def test_a_seat_name_in_the_public_block_fails_without_printing_it(passing):
    """A pending proposal whose TOOL is spelled as its seat: the census's public
    pending_by_tool then carries the seat name."""
    home, sov = passing
    _proposal(sov / "grok_bridge" / "pending_writes", 99, status="pending", tool=SEAT)
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    line = _lines(proc.stdout)["no_seat_name_in_public_block"]
    assert ": FAIL (" in line
    # The leaked name is a KEY there: the script names the field holding it,
    # never the key itself.
    assert "places holding one: 1 at substrates.grok_bridge.pending_by_tool (a key)" in line
    _no_made_up_words(out)


def test_a_known_seat_spelling_in_the_public_block_fails(passing):
    home, sov = passing
    _proposal(sov / "openai_bridge" / "pending_writes", 98, status="pending", tool="grok-xai")
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    assert proc.returncode == 1
    assert ": FAIL (" in _lines(proc.stdout)["no_seat_name_in_public_block"]


def test_the_distillate_check_fails_when_the_named_one_passes_the_landing_gate(tmp_path):
    home, sov = _home(tmp_path)
    _queues(sov)
    _distillate(sov, months=["2026-06"])  # inside its corpus: the gate passes it
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    line = _lines(proc.stdout)["landed_distillate_reads_and_is_refused"]
    assert proc.returncode == 1
    assert ": FAIL (" in line and "PASSED the landing gate, expected a refusal" in line


def test_the_distillate_check_fails_when_the_folder_does_not_read(passing):
    home, sov = passing
    d = sov / "chronicle" / "distillates"
    (d / "2026-07-09_made-up-broken.index.json").write_text("{ not json")
    proc = _run(home, sov, "--expect-refused", BAD_ID)
    line = _lines(proc.stdout)["landed_distillate_reads_and_is_refused"]
    assert proc.returncode == 1
    assert ": FAIL (the distillates folder does not read: DistillateIndexError)" in line


def test_the_distillate_check_fails_when_no_id_is_named(passing):
    home, sov = passing
    proc = _run(home, sov)
    line = _lines(proc.stdout)["landed_distillate_reads_and_is_refused"]
    assert proc.returncode == 1
    assert ": FAIL (" in line and "the refusal was not checked" in line


def test_the_distillate_check_fails_when_the_named_one_is_missing(passing):
    home, sov = passing
    proc = _run(home, sov, "--expect-refused", "2026-07-03_made-up-absent")
    line = _lines(proc.stdout)["landed_distillate_reads_and_is_refused"]
    assert proc.returncode == 1 and "expected-refused #1: not on disk" in line
