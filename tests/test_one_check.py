"""ONE command runs both suites (the one-repository build, 2026-12-01).

Since the bridge joined this repository (in `bridge/`), the check a newcomer
runs must cover both test suites, and CI must run both. These tests read the
files; they do not run the suites.
"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_make_test_all_exists_and_calls_the_script():
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "test-all:" in makefile
    assert "scripts/test_all.sh" in makefile


def test_the_script_names_both_suites():
    script = REPO / "scripts" / "test_all.sh"
    assert script.exists()
    text = script.read_text(encoding="utf-8")
    assert "tests/" in text, "the Stack suite"
    assert 'cd "$REPO/bridge"' in text, "the bridge suite, run from bridge/"
    # Both suites bind THIS checkout, never an editable install of another one.
    assert 'PYTHONPATH="$REPO/src:$REPO/clients"' in text
    assert 'PYTHONPATH="$REPO/src:$REPO/clients:$REPO/bridge"' in text


def test_ci_runs_the_bridge_suite():
    ci = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "working-directory: bridge" in ci
    assert ".[dev,bridge]" in ci


def test_bridge_dependencies_are_an_optional_extra():
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "\nbridge = [" in pyproject
