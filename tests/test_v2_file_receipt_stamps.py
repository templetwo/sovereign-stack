"""File receipts that can still be checked (version 2, plan step 8 second part;
October's Task 10).

A file receipt the server verifies at write now also records the file's byte
length (``byte_len``) and, when the file sits in a git repository, its git
blob id (``git_blob``: sha1 over ``b"blob <len>\\0" + bytes``, the id
``git hash-object --no-filters`` gives). So a file that later changes can still
be told from one that was never what the receipt said: the length and the blob
id name the bytes the server read, in a form git can look up in history.

Both fields are server stamps, like ``checked_at_write``: a caller cannot send
them. A receipt written before today, without them, reads exactly as before.

Every test uses made-up files, never a scratch root the write rules refuse, and
never the owner's record.

WHERE THE FILES SIT. Whether a file is "in a git repository" is decided by
provenance.in_git_repository, which runs no git: it looks for an entry named
``.git`` in every folder above the file, up to the filesystem root. So a test
that needs a file outside every repository, or inside only the repository it
built, cannot trust pytest's tmp_path: on Linux the platform temp folder is
/tmp, a scratch root the receipt rule refuses, and tests/conftest.py then moves
tmp_path into ``<checkout>/.pytest-tmp``, inside the Stack's own checkout. A git
setting such as GIT_CEILING_DIRECTORIES would not help, because the code under
test never asks git. Those tests take the ``outside_any_repository`` fixture
instead: a fresh folder under /var/tmp (a system temp folder on macOS and on
Linux, and not a scratch root), which the fixture proves is outside every
repository before the test uses it, by the code's own rule and by git's.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from sovereign_stack import provenance as prov
from sovereign_stack import provenance_tools, seasons

BYTES = b"made-up receipt bytes\nsecond line\n"


def _blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _no_git_ancestor(path: Path) -> bool:
    return not any((parent / ".git").exists() for parent in [path, *path.parents])


# The system temp folder that is not a scratch root, on macOS (/var/tmp ->
# /private/var/tmp, not /private/tmp) and on Linux (FHS /var/tmp, not /tmp).
_OUTSIDE_PARENT = Path("/var/tmp")


def _git_says_not_a_repository(folder: Path) -> bool:
    """git's own answer, searching every folder up to the root: no ceiling, no
    GIT_DIR or GIT_WORK_TREE from the caller, no global or system config."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES")
    }
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    proc = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--git-dir"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return proc.returncode != 0 and "not a git repository" in proc.stderr.lower()


@pytest.fixture
def outside_any_repository():
    """A fresh empty folder that is outside every git repository and not under
    a scratch root the receipt rule refuses, proven before it is handed over.

    The test FAILS (it is not skipped) when the place cannot be had, so a
    machine that cannot run these checks says so instead of passing quietly."""
    if not _OUTSIDE_PARENT.is_dir() or not os.access(_OUTSIDE_PARENT, os.W_OK):
        pytest.fail(f"precondition: {_OUTSIDE_PARENT} must be a writable folder")
    folder = Path(tempfile.mkdtemp(prefix="receipt-stamps-", dir=_OUTSIDE_PARENT))
    try:
        resolved = folder.resolve()
        for root in prov.SCRATCH_ROOTS:
            assert not resolved.is_relative_to(root), f"precondition: {resolved} is under {root}"
        assert _no_git_ancestor(folder), f"precondition: a .git sits above {folder}"
        assert not prov.in_git_repository(folder / "probe"), "precondition: the code sees a repo"
        if shutil.which("git") is not None:
            assert _git_says_not_a_repository(folder), f"precondition: git sees a repo at {folder}"
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _receipt(path: Path, data: bytes = BYTES) -> dict:
    return {"kind": "file", "ref": str(path), "sha256": hashlib.sha256(data).hexdigest()}


def _write(path: Path, data: bytes = BYTES) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_a_file_outside_any_repository_records_its_length_and_no_blob_id(
    tmp_path, outside_any_repository
):
    path = _write(outside_any_repository / "plain" / "made_up.txt")
    assert _no_git_ancestor(path), "precondition: the file must sit outside any repository"
    stamped = prov.verify_receipt_at_write(_receipt(path), tmp_path)
    assert stamped["checked_at_write"] == "verified"
    assert stamped["byte_len"] == len(BYTES)
    assert "git_blob" not in stamped


@pytest.mark.parametrize("git_marker", ["dir", "file"])
def test_a_file_inside_a_repository_records_its_git_blob_id(
    tmp_path, outside_any_repository, git_marker
):
    """A ``.git`` directory (an ordinary clone) or a ``.git`` file (a worktree
    or a submodule) both mark a repository."""
    repo = outside_any_repository / "repo"
    repo.mkdir()
    if git_marker == "dir":
        (repo / ".git").mkdir()
    else:
        (repo / ".git").write_text("gitdir: /made/up/worktree/path\n")
    path = _write(repo / "docs" / "made_up.md")
    # The file is inside THIS repository and no other: its marker is the only
    # .git anywhere above the file.
    markers = [p / ".git" for p in path.parents if os.path.lexists(p / ".git")]
    assert markers == [repo / ".git"], f"precondition: .git entries above the file: {markers}"
    stamped = prov.verify_receipt_at_write(_receipt(path), tmp_path)
    assert stamped["checked_at_write"] == "verified"
    assert stamped["byte_len"] == len(BYTES)
    assert stamped["git_blob"] == _blob_id(BYTES)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_the_blob_id_is_the_one_git_itself_computes(tmp_path):
    """An independent check of the formula: git's own hash-object, which
    reads the file and touches no repository (no -w)."""
    path = _write(tmp_path / "repo" / "made_up.bin", bytes(range(256)) * 3)
    (tmp_path / "repo" / ".git").mkdir()
    stamped = prov.verify_receipt_at_write(_receipt(path, bytes(range(256)) * 3), tmp_path)
    git = subprocess.run(
        ["git", "hash-object", "--no-filters", str(path)],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    assert stamped["git_blob"] == git.stdout.strip()


def test_a_mismatched_receipt_gets_no_new_fields(tmp_path):
    """Narrow on purpose: the two fields describe bytes the receipt vouched
    for. On a mismatch the bytes read are not the receipt's, so nothing is
    added beyond today's stamp."""
    path = _write(tmp_path / "repo" / "made_up.txt")
    (tmp_path / "repo" / ".git").mkdir()
    stamped = prov.verify_receipt_at_write({**_receipt(path), "sha256": "0" * 64}, tmp_path)
    assert stamped["checked_at_write"] == "mismatch"
    assert "byte_len" not in stamped
    assert "git_blob" not in stamped


@pytest.mark.parametrize("forged", [{"byte_len": 3}, {"git_blob": "a" * 40}])
def test_a_caller_cannot_send_the_new_fields(tmp_path, forged):
    path = _write(tmp_path / "made_up.txt")
    with pytest.raises(prov.ReceiptError, match="unknown receipt key"):
        prov.verify_receipt_at_write({**_receipt(path), **forged}, tmp_path)


def _entry(receipt: dict) -> dict:
    return {
        "timestamp": "2026-12-02T12:00:00+00:00",
        "domain": "fx-receipts",
        "content": "a made-up claim with a file receipt",
        "layer": "ground_truth",
        "verified_by": [receipt],
    }


def test_an_old_shaped_receipt_reads_as_before(tmp_path, outside_any_repository):
    """A receipt stored before today (no byte_len, no git_blob) and one stored
    today read the same through both read-time checks: season_review's
    re-verify and inspect_claim's receipt view. The file sits outside any
    repository, so the only new field is byte_len."""
    path = _write(outside_any_repository / "made_up.txt")
    assert _no_git_ancestor(path), "precondition: the file must sit outside any repository"
    old = {**_receipt(path), "checked_at_write": "verified"}
    new = prov.verify_receipt_at_write(_receipt(path), tmp_path)
    assert set(new) - set(old) == {"byte_len"}

    old_rows = seasons.reverify_file_receipts([_entry(old)])
    new_rows = seasons.reverify_file_receipts([_entry(new)])
    assert [r["status"] for r in old_rows] == [r["status"] for r in new_rows]
    assert old_rows[0]["status"] not in ("unreadable", "never_verified")

    old_views = provenance_tools._receipt_views(_entry(old), tmp_path, verify_receipts=True)
    new_views = provenance_tools._receipt_views(_entry(new), tmp_path, verify_receipts=True)
    assert old_views == new_views
    assert old_views[0]["checked_now"] == "verified"


def test_the_new_fields_do_not_move_the_claim_id(tmp_path):
    path = _write(tmp_path / "made_up.txt")
    old = {**_receipt(path), "checked_at_write": "verified"}
    new = prov.verify_receipt_at_write(_receipt(path), tmp_path)
    assert prov.derive_claim_id(_entry(old)) == prov.derive_claim_id(_entry(new))
