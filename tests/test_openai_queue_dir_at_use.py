"""The openai_bridge queue folder resolves when used, from the Stack's root.

clients/openai_bridge/pending_writes.py fixed PENDING_DIR to
Path.home() / ".sovereign" / "openai_bridge" / "pending_writes" at import, so
neither a test nor an owner whose Stack is rooted elsewhere could move it
without rebinding the module name. It now resolves on every use through
provenance.default_sovereign_root (SOVEREIGN_ROOT, else ~/.sovereign); a
rebound PENDING_DIR is still honoured. With SOVEREIGN_ROOT unset the path is
the old one, byte for byte.

Every write here lands under a temporary folder: the openai_tmp fixture
rebinds the audit chain's five names, and the queue is pointed at a temporary
SOVEREIGN_ROOT.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from tests.test_ring2_post_v121_regressions import openai_tmp  # noqa: F401  (fixture)


def test_default_path_is_the_old_path_byte_for_byte(tmp_path, monkeypatch):
    import openai_bridge.pending_writes as opw

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOVEREIGN_ROOT", raising=False)
    old = Path.home() / ".sovereign" / "openai_bridge" / "pending_writes"
    assert str(opw._resolve_pending_dir()) == str(old)
    assert str(opw._pending_dir()) == str(old)
    # An empty SOVEREIGN_ROOT is "unset", as provenance.default_sovereign_root reads it.
    monkeypatch.setenv("SOVEREIGN_ROOT", "")
    assert str(opw._pending_dir()) == str(old)


def test_the_queue_follows_the_stack_root_at_use(openai_tmp, tmp_path, monkeypatch):  # noqa: F811
    import openai_bridge.cli as oai_cli
    import openai_bridge.pending_writes as opw

    # openai_tmp rebinds PENDING_DIR; put the import-time object back so the
    # module resolves the folder itself (the audit names stay rebound).
    monkeypatch.setattr(opw, "PENDING_DIR", opw._PENDING_DIR_AT_IMPORT)
    for n in ("first", "second"):
        root = tmp_path / n / ".sovereign"
        monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
        p = opw.create_pending_write(
            "propose_insight",
            {"content": f"made-up {n}", "domain": "fixture", "layer": "hypothesis"},
            source_instance="made-up-seat",
        )
        queue = root / "openai_bridge" / "pending_writes"
        assert list(queue.glob(f"*{p.proposal_id[:8]}*.json")), n
        assert [x["proposal_id"] for x in opw.list_pending_writes()] == [p.proposal_id]
        out = CliRunner().invoke(oai_cli.cli, ["show", p.proposal_id[:8]]).output
        assert p.proposal_id in out


def test_a_rebound_pending_dir_is_still_honoured(openai_tmp, tmp_path, monkeypatch):  # noqa: F811
    import openai_bridge.pending_writes as opw

    elsewhere = tmp_path / "rebound"
    monkeypatch.setattr(opw, "PENDING_DIR", elsewhere)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path / "ignored"))
    assert opw._pending_dir() == elsewhere
    p = opw.create_pending_write(
        "propose_insight",
        {"content": "made-up", "domain": "fixture", "layer": "hypothesis"},
        source_instance="made-up-seat",
    )
    assert list(elsewhere.glob(f"*{p.proposal_id[:8]}*.json"))
    assert not (tmp_path / "ignored").exists()


@pytest.mark.parametrize("which", ["openai-cli", "bridge-source-openai"])
def test_with_the_root_moved_both_clis_find_the_proposal(openai_tmp, tmp_path, monkeypatch, which):  # noqa: F811
    """Completed 2026-12-01: no reader of this queue folder is left in the
    home. A proposal filed under a moved root is listed, shown, approved and
    dry-run committed through both CLIs."""
    import openai_bridge.pending_writes as opw

    monkeypatch.setattr(opw, "PENDING_DIR", opw._PENDING_DIR_AT_IMPORT)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    root = tmp_path / "moved" / ".sovereign"
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    p = opw.create_pending_write(
        "propose_insight",
        {"content": "made-up moved", "domain": "fixture", "layer": "hypothesis"},
        source_instance="made-up-seat",
    )
    pid = p.proposal_id
    assert list((root / "openai_bridge" / "pending_writes").glob(f"*{pid[:8]}*.json"))

    if which == "openai-cli":
        import openai_bridge.cli as mod

        group, pre = mod.cli, []
    else:
        from bridge_core import cli as mod

        group, pre = mod.cli, ["--source", "openai"]

    run = CliRunner().invoke
    listed = run(group, [*pre, "list-pending"])
    assert pid[:8] in listed.output, listed.output
    shown = run(group, [*pre, "show", pid[:8]])
    assert pid in shown.output, shown.output
    approved = run(group, [*pre, "approve", pid, "--by", "made-up-reviewer"])
    assert approved.exit_code == 0, approved.output
    dry = run(group, [*pre, "commit", pid, "--by", "made-up-orderer"])
    assert dry.exit_code == 0 and "Dry-run commit" in dry.output, dry.output
    on_disk = json.loads(
        next((root / "openai_bridge" / "pending_writes").glob(f"*{pid[:8]}*.json")).read_text()
    )
    assert on_disk["status"] == "approved"
    # The audit chain did not move with the queue (not in this build): it is
    # where hash_chain points (here the fixture's folder), and it verifies.
    import openai_bridge.hash_chain as oh

    assert oh.verify_chain()[0] is True
    # Nothing was filed under the (temporary) home.
    assert not (home / ".sovereign" / "openai_bridge" / "pending_writes").exists()
