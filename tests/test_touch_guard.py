"""No test reads or writes under the live record's root (H2, plan 2 Tasks 18-19).

Two halves, both installed by tests/conftest.py at its own import:
  * HOME points at a folder made for the run, so every Path.home()/.sovereign
    bound at import lands there, never in the owner's store;
  * an audit hook fails any test that opens, lists, makes, renames, removes or
    chmods a path under the live root, naming the test and the path.

Every probe below READS a made-up name under the live root that does not
exist (no probe writes, so a broken guard could not change the store). The
hook raises at the audit event, BEFORE the operating system is asked, so even
a failing guard here could only ever get "no such file".
"""

from __future__ import annotations

import glob
import os
import pwd
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from sovereign_stack import live_store_guard as lsg

REAL_LIVE = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sovereign"
PROBE = REAL_LIVE / "__touch_guard_probe_made_up_name_never_exists__"
WT = Path(__file__).resolve().parent.parent


def test_the_guard_is_installed_and_judges_the_real_root():
    assert lsg.touch_guard_root() == os.path.normpath(str(REAL_LIVE.resolve()))


def test_home_points_at_the_runs_own_folder():
    assert Path.home().resolve() != REAL_LIVE.parent.resolve()
    assert not str((Path.home() / ".sovereign").resolve()).startswith(str(REAL_LIVE.resolve()))


def test_server_bound_its_root_off_the_live_store_at_import():
    """server.py builds DEFAULT_ROOT, loads the spiral state and makes its
    folders AT IMPORT; all of it now lands in the run's home."""
    from sovereign_stack import server

    for value in (server.DEFAULT_ROOT, server.CHRONICLE_ROOT, server.handoff_engine.root):
        assert not str(Path(value).resolve()).startswith(str(REAL_LIVE.resolve())), value


@pytest.mark.parametrize(
    "touch",
    [
        lambda: open(PROBE),  # noqa: SIM115
        lambda: PROBE.read_text(),
        lambda: os.listdir(PROBE),
        lambda: glob.glob(str(PROBE / "*")),
    ],
    ids=["open", "read_text", "listdir", "glob"],
)
def test_a_touch_under_the_live_root_is_refused_naming_test_and_path(touch, request):
    with pytest.raises(lsg.LiveStoreTouched) as e:
        touch()
    message = str(e.value)
    assert "TOUCHED THE LIVE RECORD" in message
    assert request.node.nodeid in message
    assert str(PROBE) in message
    # Consumed here so this test's own teardown check does not fail it: the
    # guard did its job and the proof is above.
    taken = lsg.take_touches()
    assert taken and all(t[2] == str(PROBE) for t in taken)


def test_a_path_outside_the_live_root_is_not_a_touch(tmp_path):
    (tmp_path / "x").write_text("made up")
    assert (tmp_path / "x").read_text() == "made up"
    assert os.listdir(tmp_path) == ["x"]
    assert lsg.take_touches() == []


def test_a_sibling_whose_name_only_starts_like_the_root_is_not_a_touch():
    sibling = Path(str(REAL_LIVE) + "-made-up-sibling") / "x"
    with pytest.raises(FileNotFoundError):
        open(sibling)  # noqa: SIM115
    assert lsg.take_touches() == []


_MADE_UP_TESTS = textwrap.dedent(
    f"""
    from pathlib import Path

    PROBE = Path({str(PROBE)!r})


    def test_reaches_for_the_real_root():
        PROBE.read_text()


    def test_swallows_the_refusal():
        try:
            PROBE.read_text()
        except Exception:
            pass


    def test_stays_in_its_own_folder(tmp_path):
        (tmp_path / "x").write_text("made up")
    """
)


def _run_inner(tmp_path: Path, files: dict[str, str]) -> subprocess.CompletedProcess:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(WT / "src"), str(WT / "clients"), str(WT)])
    env.pop("PYTEST_CURRENT_TEST", None)
    env.pop("SOVEREIGN_TEST_TOUCH_GUARD", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "tests.conftest",
            "--rootdir",
            str(tmp_path),
            str(tmp_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_made_up_tests_that_reach_for_the_real_root_fail_by_name(tmp_path):
    proc = _run_inner(tmp_path, {"test_made_up.py": _MADE_UP_TESTS})
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    assert "FAILED test_made_up.py::test_reaches_for_the_real_root" in out, out
    # Swallowed by a broad except: its call passes, and its teardown fails it,
    # by name (pytest reports a teardown failure as an ERROR).
    assert "ERROR test_made_up.py::test_swallows_the_refusal" in out, out
    assert "test_stays_in_its_own_folder" not in out.split("short test summary")[-1]
    assert "TOUCHED THE LIVE RECORD" in out and str(PROBE) in out


def test_a_module_that_touches_the_real_root_at_import_fails_collection(tmp_path):
    proc = _run_inner(
        tmp_path,
        {
            "test_import_touch.py": (
                f"from pathlib import Path\nPath({str(PROBE)!r}).read_text()\n"
                "def test_never_runs():\n    pass\n"
            )
        },
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert "collecting test_import_touch.py" in out, out
    assert "TOUCHED THE LIVE RECORD" in out and str(PROBE) in out
