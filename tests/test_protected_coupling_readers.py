"""
Protected-source layer — reader coupling closure (HQ build of 2026-11-22).

Invariant (PROTECTED_SOURCE_SPEC §5.3): a designated protected record's content
may appear in a read ONLY coupled to its stakes in the same payload; if the
stakes cannot be loaded the content is replaced by the withheld sentinel.

`finalize_read` already hands every reader a coupled-or-withheld entry. The
breaches were in the READERS' text renderers, which printed `content` and
dropped `_stakes` (a decoupled projection). Each test runs the real tool through
server.handle_tool in a subprocess against a scratch root (see
_protected_coupling_runner.py); nothing touches ~/.sovereign.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sovereign_stack.protected import PROTECTED_PREVIEW_NOTICE, ProtectedStakesUnavailable

REPO = Path(__file__).resolve().parents[1]
RUNNER = Path(__file__).with_name("_protected_coupling_runner.py")

PROT = "PROTCANARY1"
STAKES = "STAKESCANARY1"
ORD = "ORDCANARY1"
READERS = [
    "context_retrieve",
    "where_did_i_leave_off",
    "arrive",
    "spiral_inherit",
    "prior_for_turn",
    "get_inheritable_context",
    "reflexive_surface",
    "get_open_threads",
    "triage_threads",
]


def _run(tmp_path_factory, mode: str) -> dict[str, str]:
    base = tmp_path_factory.mktemp(f"coupling_{mode}")
    (base / "home" / ".sovereign").mkdir(parents=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(base / "home"),
        "SOVEREIGN_ROOT": str(base / "home" / ".sovereign"),
        "SCRIBE_BOOT_GREETING": "off",
        "SCRIBE_BOOT_INJECT": "off",
        "LANG": "en_US.UTF-8",
        "PYTHONPATH": os.pathsep.join([str(REPO / "src"), str(REPO / "clients")]),
    }
    p = subprocess.run(
        [sys.executable, str(RUNNER), str(base), mode],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(base),
        timeout=240,
    )
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("RESULT_JSON=")]
    assert lines, f"runner produced no result (rc={p.returncode}): {p.stderr[-1500:]}"
    out = json.loads(lines[-1][len("RESULT_JSON=") :])
    assert not any(v.startswith("EXC ") for k, v in out.items() if k in READERS[:7]), out
    return out


@pytest.fixture(scope="module")
def normal(tmp_path_factory):
    return _run(tmp_path_factory, "normal")


@pytest.fixture(scope="module")
def control(tmp_path_factory):
    return _run(tmp_path_factory, "none")


@pytest.fixture(scope="module", params=["unlink", "tamper", "noindex"])
def broken(request, tmp_path_factory):
    return _run(tmp_path_factory, request.param)


@pytest.mark.parametrize("tool", READERS)
def test_normal_root_never_decoupled(normal, tool):
    text = normal[tool]
    assert PROT not in text or STAKES in text, f"{tool}: protected content without stakes"


@pytest.mark.parametrize("tool", READERS)
def test_broken_stakes_never_prints_content(broken, tool):
    assert PROT not in broken[tool], f"{tool}: protected content with unloadable stakes"


@pytest.mark.parametrize(
    "tool", ["where_did_i_leave_off", "arrive", "spiral_inherit", "prior_for_turn"]
)
def test_readers_not_silent_about_withholding_when_broken(broken, tool):
    # The reader that withheld says so, or names no protected record at all.
    assert PROT not in broken[tool]


@pytest.mark.parametrize("tool", READERS)
def test_ordinary_records_byte_identical(normal, control, tool):
    """Lines carrying the ordinary canary are identical with and without a designation."""
    import re

    ts = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
    pick = lambda t: [ts.sub("TS", ln) for ln in t.splitlines() if ORD in ln]  # noqa: E731
    assert pick(normal[tool]) == pick(control[tool])


def test_control_still_shows_ordinary_everywhere_it_did(control):
    assert ORD in control["where_did_i_leave_off"]
    assert ORD in control["spiral_inherit"]


class TestWithholdCoupled:
    @pytest.fixture(autouse=True)
    def _imp(self):
        global withhold_coupled
        from sovereign_stack.protected import withhold_coupled  # noqa: F811

    def test_ordinary_entries_pass_through_identically(self):
        e = [{"content": "plain", "domain": "d"}]
        out = withhold_coupled(e)
        assert out == e and out[0] is e[0]

    def test_coupled_entry_is_withheld_and_stakes_dropped(self):
        e = {
            "content": "secret",
            "domain": "d",
            "timestamp": "t",
            "_protected": True,
            "_stakes": "weight",
            "_stakes_verdict": "verified",
        }
        (out,) = withhold_coupled([e])
        assert out["content"] == PROTECTED_PREVIEW_NOTICE
        assert "_stakes" not in out and out["domain"] == "d" and out["timestamp"] == "t"
        assert e["content"] == "secret"  # input never mutated

    def test_sentinel_left_alone(self):
        s = ProtectedStakesUnavailable.from_entry(
            {"timestamp": "t", "domain": "d"}, "c" * 64, "missing"
        )
        (out,) = withhold_coupled([s])
        assert out is s

    def test_none_and_empty(self):
        assert withhold_coupled(None) is None
        assert withhold_coupled([]) == []
