"""The built package carries the Gemini door (the Gemini door tidy-up of 2026-12-07).

`[tool.hatch.build.targets.wheel] packages` in pyproject.toml lists what a
built (non-editable) install contains. The SSE server imports every door
inside a broad try/except, so a door missing from that list is not an error
in a built install: the door is silently off ("Gemini door not loaded"), and
`bridge --source=gemini` fails at its import. An editable install puts
clients/ on the path and hides the gap, which is how it went unseen.

The rule held here: every package folder under clients/ that
src/sovereign_stack/sse_server.py or clients/bridge_core/cli.py imports, at
any depth (inside try blocks and functions too), is in that list.

Read without tomllib, so the test runs on Python 3.10 as well (CI's matrix
still runs it, and 3.10 has no tomllib): the section is cut out by its header
and the list read with ast.literal_eval.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
IMPORTERS = ("src/sovereign_stack/sse_server.py", "clients/bridge_core/cli.py")


def _wheel_packages(text: str) -> list[str]:
    section = re.search(
        r"^\[tool\.hatch\.build\.targets\.wheel\][ \t]*\n(.*?)(?=^\[|\Z)", text, re.M | re.S
    )
    assert section, "no [tool.hatch.build.targets.wheel] section in pyproject.toml"
    packages = re.search(r"^packages\s*=\s*(\[.*?\])", section.group(1), re.M | re.S)
    assert packages, "no packages list in the wheel section"
    value = ast.literal_eval(packages.group(1))
    assert isinstance(value, list) and all(isinstance(p, str) for p in value)
    return value


def _client_package_folders() -> set[str]:
    return {
        p.name for p in (REPO / "clients").iterdir() if p.is_dir() and (p / "__init__.py").is_file()
    }


def _top_level_imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def _imported_client_packages() -> dict[str, set[str]]:
    folders = _client_package_folders()
    return {rel: _top_level_imports(REPO / rel) & folders for rel in IMPORTERS}


def test_t2_the_walker_sees_the_gemini_door_imported_by_both_files():
    # Positive control: if the walker saw nothing, the next test would pass on
    # an empty set.
    found = _imported_client_packages()
    for rel in IMPORTERS:
        assert "gemini_bridge" in found[rel], (rel, found[rel])
        assert "bridge_core" in found[rel], (rel, found[rel])


def test_t2_every_imported_client_package_is_in_the_wheel():
    packages = set(_wheel_packages((REPO / "pyproject.toml").read_text(encoding="utf-8")))
    missing = {
        f"clients/{name}"
        for names in _imported_client_packages().values()
        for name in names
        if f"clients/{name}" not in packages
    }
    assert not missing, f"imported but not in the wheel's packages list: {sorted(missing)}"


def test_t2_the_reader_finds_a_missing_package():
    # The reader can fail: a list without the door reads as missing.
    text = (
        "[tool.hatch.build.targets.wheel]\n"
        'packages = ["src/sovereign_stack", "clients/bridge_core"]\n\n'
        "[tool.hatch.build.targets.wheel.force-include]\n"
        '"a" = "b"\n'
    )
    assert "clients/gemini_bridge" not in _wheel_packages(text)
    assert _wheel_packages(text) == ["src/sovereign_stack", "clients/bridge_core"]
