"""
The package reports the version of the tree it runs from (plan step 12, 2026-12-02).

This Stack runs as an editable install: the working tree IS the running code.
`sovereign_stack.__version__` used to come only from the installed package's
metadata, a snapshot written at the last install that does not move when the
tree moves. The bridge has read pyproject.toml in the tree since its own fix of
2026-07-11, so after a version change the two doors of one Stack stated two
versions until someone reinstalled.

Now the package reads its version, in order, from:
  1. the pyproject.toml of THIS project (name "sovereign-stack") at the root of
     the source tree it was imported from (<root>/src/sovereign_stack/);
  2. the installed package's metadata, as before;
  3. the literal fallback, as before.
Any failure in (1) falls through to (2); nothing raises at import.

The tests below use temporary folders and made-up versions only. The
whole-package checks run in a child interpreter with HOME and SOVEREIGN_ROOT
pointed at fresh temporary folders, importing a COPY of this worktree's package
laid out under a made-up tree, beside made-up installed metadata.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import sovereign_stack

_REPO = Path(__file__).resolve().parent.parent
_PACKAGE_SRC = _REPO / "src" / "sovereign_stack"
_CLIENTS = _REPO / "clients"
_BRIDGE_DIR = _REPO / "bridge"

TREE_VERSION = "7.7.7"  # made up: what the made-up tree's pyproject.toml says
METADATA_VERSION = "9.9.9"  # made up: what the made-up installed metadata says

# Python 3.10 (the project's declared minimum, run by its CI) has no tomllib.
# There the tree step is skipped by design and the package reports the
# installed metadata, so a test that expects the TREE's version skips.
_HAS_TOML = importlib.util.find_spec("tomllib") is not None
needs_toml = pytest.mark.skipif(
    not _HAS_TOML,
    reason="no tomllib on this Python (3.10): the tree step is skipped by design",
)


def _pyproject(name: str = "sovereign-stack", version: str = TREE_VERSION) -> str:
    return f'[project]\nname = "{name}"\nversion = "{version}"\n'


def _layout(root: Path, pyproject_text: str | None) -> Path:
    """A made-up source tree <root>/src/sovereign_stack/__init__.py; returns the
    __init__.py path (an empty file: the helper only reads the layout)."""
    pkg = root / "src" / "sovereign_stack"
    pkg.mkdir(parents=True)
    init = pkg / "__init__.py"
    init.write_text("")
    if pyproject_text is not None:
        (root / "pyproject.toml").write_text(pyproject_text)
    return init


# ── 1. The helper, in process, on made-up layouts ────────────────────────────


class TestVersionFromTree:
    @needs_toml
    def test_reads_this_projects_version(self, tmp_path):
        init = _layout(tmp_path, _pyproject())
        assert sovereign_stack._version_from_tree(str(init)) == TREE_VERSION

    def test_no_pyproject_gives_none(self, tmp_path):
        init = _layout(tmp_path, None)
        assert sovereign_stack._version_from_tree(str(init)) is None

    def test_other_project_name_is_ignored(self, tmp_path):
        init = _layout(tmp_path, _pyproject(name="some-other-project"))
        assert sovereign_stack._version_from_tree(str(init)) is None

    def test_name_must_match_exactly(self, tmp_path):
        # The narrower reading: the name as this project's pyproject.toml spells
        # it, not every spelling the packaging rules would normalise to it.
        init = _layout(tmp_path, _pyproject(name="sovereign_stack"))
        assert sovereign_stack._version_from_tree(str(init)) is None

    @pytest.mark.parametrize(
        "text",
        [
            "[project\nname = ",  # not TOML at all
            '[project]\nname = "sovereign-stack"\n',  # no version (e.g. dynamic)
            '[project]\nname = "sovereign-stack"\nversion = 2\n',  # not a string
            '[project]\nname = "sovereign-stack"\nversion = ""\n',  # empty
            'project = "sovereign-stack"\n',  # project is not a table
            "",  # empty file
            b"\xff\xfe\x00not utf-8".decode("latin-1"),  # bytes TOML refuses
        ],
    )
    def test_malformed_file_falls_through(self, tmp_path, text):
        init = _layout(tmp_path, text)
        assert sovereign_stack._version_from_tree(str(init)) is None

    def test_pyproject_that_is_a_folder_falls_through(self, tmp_path):
        init = _layout(tmp_path, None)
        (tmp_path / "pyproject.toml").mkdir()
        assert sovereign_stack._version_from_tree(str(init)) is None

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads any file")
    def test_unreadable_file_falls_through(self, tmp_path):
        init = _layout(tmp_path, _pyproject())
        pp = tmp_path / "pyproject.toml"
        pp.chmod(0)
        try:
            assert sovereign_stack._version_from_tree(str(init)) is None
        finally:
            pp.chmod(0o600)

    def test_not_a_source_tree_layout_is_ignored(self, tmp_path):
        # A wheel install: <prefix>/site-packages/sovereign_stack/__init__.py.
        # Even with this project's pyproject.toml one level up it is not read,
        # so a normal install behaves exactly as before.
        pkg = tmp_path / "site-packages" / "sovereign_stack"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("")
        (tmp_path / "pyproject.toml").write_text(_pyproject())
        (tmp_path / "site-packages" / "pyproject.toml").write_text(_pyproject())
        assert sovereign_stack._version_from_tree(str(pkg / "__init__.py")) is None

    @pytest.mark.parametrize("bad", [None, "", 12, object()])
    def test_bad_argument_does_not_raise(self, bad):
        assert sovereign_stack._version_from_tree(bad) is None

    @staticmethod
    def _sized_pyproject(size: int) -> bytes:
        """A valid pyproject.toml of exactly `size` bytes: the project table,
        then one comment line padded to length."""
        head = _pyproject().encode()
        pad = size - len(head) - 2  # the "#" and the final newline
        assert pad >= 0
        return head + b"#" + b"x" * pad + b"\n"

    @needs_toml
    def test_file_at_the_size_bound_is_read(self, tmp_path):
        limit = sovereign_stack._PYPROJECT_MAX_BYTES
        init = _layout(tmp_path, None)
        (tmp_path / "pyproject.toml").write_bytes(self._sized_pyproject(limit))
        assert (tmp_path / "pyproject.toml").stat().st_size == limit
        assert sovereign_stack._version_from_tree(str(init)) == TREE_VERSION

    def test_file_one_byte_over_the_size_bound_falls_through(self, tmp_path):
        limit = sovereign_stack._PYPROJECT_MAX_BYTES
        init = _layout(tmp_path, None)
        (tmp_path / "pyproject.toml").write_bytes(self._sized_pyproject(limit + 1))
        assert (tmp_path / "pyproject.toml").stat().st_size == limit + 1
        assert sovereign_stack._version_from_tree(str(init)) is None

    def test_no_toml_reader_falls_through(self, tmp_path, monkeypatch):
        # Imitates Python 3.10 on any Python: a None entry in sys.modules makes
        # `import tomllib` raise ImportError, as a missing module does.
        init = _layout(tmp_path, _pyproject())
        monkeypatch.setitem(sys.modules, "tomllib", None)
        assert sovereign_stack._version_from_tree(str(init)) is None


# ── 2. The whole package, in a child interpreter, from a made-up tree ────────


def _made_up_install(tmp_path: Path, pyproject_text: str | None) -> dict:
    """Copy this worktree's package under <tmp>/root/src, write the made-up
    pyproject.toml (if any) and a made-up installed-metadata folder stating
    METADATA_VERSION, and return the child environment."""
    root = tmp_path / "root"
    shutil.copytree(
        _PACKAGE_SRC,
        root / "src" / "sovereign_stack",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (root / ".git").mkdir()  # the bridge finds its tree by a .git entry
    if pyproject_text is not None:
        (root / "pyproject.toml").write_text(pyproject_text)
    dist = tmp_path / "site" / f"sovereign_stack-{METADATA_VERSION}.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: sovereign-stack\nVersion: {METADATA_VERSION}\n"
    )
    home = tmp_path / "home"
    home.mkdir()
    sov_root = tmp_path / "sovereign-root"
    sov_root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOVEREIGN_")}
    # No credential reaches the child and the boot greeting stays off, so no
    # child can call a paid outside service (HQ's rule of 2026-12-02).
    for key in (
        "BRIDGE_TOKEN",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_API_KEY_SCRIBE",
        "OPENAI_API_KEY",
        "XAI_API_KEY",
    ):
        env.pop(key, None)
    env.update(
        {
            "SCRIBE_BOOT_GREETING": "off",
            "HOME": str(home),
            "SOVEREIGN_ROOT": str(sov_root),
            # A path that does not exist: the bridge reads no credential file.
            "SOVEREIGN_BRIDGE_ENV_FILE": str(tmp_path / "no-such-bridge.env"),
            "HQ_PUSH_DISABLED": "1",
            "SOVEREIGN_DASHBOARD_NO_EXTERNAL_PROBES": "1",
            "PYTHONPATH": os.pathsep.join(
                [str(root / "src"), str(tmp_path / "site"), str(_CLIENTS)]
            ),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return {"root": root, "env": env}


def _run_child(made: dict, code: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=made["env"],
        cwd=str(made["root"].parent),
        capture_output=True,
        text=True,
        # 120 s, set by this test's builder on 2026-12-02 so a hung child fails
        # the test instead of hanging the suite; measured: the slowest child
        # here (server and bridge import plus one heartbeat) runs in about a
        # second, the whole file in 1.4 s; when reached, subprocess raises
        # TimeoutExpired, kills the child, and the test fails naming it.
        timeout=120,
    )
    # The last 4,000 characters of the child's stderr, set by this test's
    # builder on 2026-12-02 to keep a failure message readable while keeping
    # the exception that matters, which a traceback prints last; chosen, not
    # measured; when a longer stderr reaches it, only the failure message is
    # cut from the front, and the test fails exactly as it would anyway.
    assert proc.returncode == 0, proc.stderr[-4000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    # The child must have imported the COPY, or the test proves nothing.
    assert Path(out["file"]).resolve().is_relative_to(made["root"].resolve()), out
    return out


_PACKAGE_PROBE = (
    "import json, sovereign_stack\n"
    "print(json.dumps({'file': sovereign_stack.__file__, "
    "'version': sovereign_stack.__version__}))\n"
)


class TestPackageReportsTheTree:
    @needs_toml
    def test_tree_wins_over_installed_metadata(self, tmp_path):
        made = _made_up_install(tmp_path, _pyproject())
        assert _run_child(made, _PACKAGE_PROBE)["version"] == TREE_VERSION

    def test_without_toml_reader_reports_the_metadata(self, tmp_path):
        # Python 3.10 imitated on any Python: the child hides tomllib before
        # importing the package. A valid tree is present; the package must
        # import without raising and report the installed metadata.
        made = _made_up_install(tmp_path, _pyproject())
        code = "import sys\nsys.modules['tomllib'] = None\n" + _PACKAGE_PROBE
        assert _run_child(made, code)["version"] == METADATA_VERSION

    def test_no_pyproject_reports_the_metadata(self, tmp_path):
        made = _made_up_install(tmp_path, None)
        assert _run_child(made, _PACKAGE_PROBE)["version"] == METADATA_VERSION

    def test_other_project_name_reports_the_metadata(self, tmp_path):
        made = _made_up_install(tmp_path, _pyproject(name="some-other-project"))
        assert _run_child(made, _PACKAGE_PROBE)["version"] == METADATA_VERSION

    def test_malformed_pyproject_imports_and_reports_the_metadata(self, tmp_path):
        made = _made_up_install(tmp_path, "[project\nname = ")
        assert _run_child(made, _PACKAGE_PROBE)["version"] == METADATA_VERSION


class TestHeartbeatMatchesTheBridge:
    @needs_toml
    def test_heartbeat_version_equals_the_bridges_for_the_same_tree(self, tmp_path):
        made = _made_up_install(tmp_path, _pyproject())
        code = (
            "import asyncio, json, sys\n"
            "from pathlib import Path\n"
            "import sovereign_stack\n"
            "from sovereign_stack import server\n"
            "hb = json.loads(asyncio.run(server.handle_tool('heartbeat', {}))[0].text)\n"
            f"sys.path.insert(0, {str(_BRIDGE_DIR)!r})\n"
            "import bridge\n"
            "print(json.dumps({'file': sovereign_stack.__file__, "
            "'heartbeat': hb['version'], 'bridge': bridge.VERSION}))\n"
        )
        out = _run_child(made, code)
        assert out["bridge"] == TREE_VERSION, out
        assert out["heartbeat"] == out["bridge"], out
