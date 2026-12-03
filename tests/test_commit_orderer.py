"""The queue records who ordered a commit (both drains: bridge_core and openai).

Before 2026-12-01 commit_pending_write took no name and every audit event it
wrote carried the actor "bridge", so the record could not say who ordered a
write into the chronicle. Now the name is REQUIRED, checked by approve's own
rule (_require_reviewer) before anything is written, stored on the proposal as
`committed_by`, and written as the actor of the commit's audit events.

Nothing about who MAY commit changes. A proposal committed before this build
has no `committed_by` key and shows its orderer as not recorded.

Offline: every store is a temporary folder (the fixtures of
test_ring2_post_v121_regressions), httpx.post is replaced, names are made up.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest
from click.testing import CliRunner

from tests.test_ring2_post_v121_regressions import (  # noqa: F401  (fixtures)
    _stack_response,
    core_ctx,
    openai_tmp,
)

ORDERER = "made-up-orderer"


# ── one small adapter per drain, so every test runs on both ─────────────────


class _Core:
    def __init__(self, ctx):
        import bridge_core.pending_writes as pw
        from bridge_core.audit import read_audit_trail
        from bridge_core.hash_chain import verify_chain

        self.pw, self.ctx = pw, ctx
        self._trail, self._verify = read_audit_trail, verify_chain
        self.token_env = ctx.bridge_rest_token_env

    def create(self):
        return self.pw.create_pending_write(
            self.ctx,
            "propose_insight",
            {"content": "a made-up proposal", "domain": "fixture", "layer": "hypothesis"},
            source_instance="made-up-seat",
        )

    def approve(self, pid):
        return self.pw.approve_pending_write(self.ctx, pid, approved_by="made-up-reviewer")

    def commit(self, pid, live, **kw):
        return self.pw.commit_pending_write(self.ctx, pid, live=live, **kw)

    def retry(self, pid):
        return self.pw.retry_pending_write(self.ctx, pid, actor="made-up-reviewer")

    def trail(self, pid=None):
        return self._trail(self.ctx, proposal_id=pid)

    def verify(self):
        return self._verify(self.ctx)

    def append_old_commit_event(self, pid):
        from bridge_core.audit import AuditEvent, append_audit_event

        append_audit_event(self.ctx, AuditEvent.COMMITTED, proposal_id=pid, actor="bridge")

    def files(self):
        return [self.ctx.pending_writes_dir, self.ctx.audit_dir]


class _OpenAI:
    def __init__(self, root):
        import openai_bridge.audit as oa
        import openai_bridge.hash_chain as oh
        import openai_bridge.pending_writes as opw

        self.pw, self.oa, self.oh, self.root = opw, oa, oh, root
        self.token_env = "BRIDGE_TOKEN"

    def create(self):
        return self.pw.create_pending_write(
            "propose_insight",
            {"content": "a made-up proposal", "domain": "fixture", "layer": "hypothesis"},
            source_instance="made-up-seat",
        )

    def approve(self, pid):
        return self.pw.approve_pending_write(pid, approved_by="made-up-reviewer")

    def commit(self, pid, live, **kw):
        return self.pw.commit_pending_write(pid, live=live, **kw)

    def retry(self, pid):
        return self.pw.retry_pending_write(pid, actor="made-up-reviewer")

    def trail(self, pid=None):
        return self.oa.read_audit_trail(proposal_id=pid)

    def verify(self):
        return self.oh.verify_chain()

    def append_old_commit_event(self, pid):
        self.oa.append_audit_event(self.oa.AuditEvent.COMMITTED, proposal_id=pid, actor="bridge")

    def files(self):
        return [self.root]


@pytest.fixture(params=["core", "openai"])
def drain(request, tmp_path, monkeypatch, tmp_sovereign_root):
    if request.param == "core":
        d = _Core(request.getfixturevalue("core_ctx"))
    else:
        d = _OpenAI(request.getfixturevalue("openai_tmp"))
    monkeypatch.setenv(d.token_env, "t")
    return d


def _snapshot(dirs) -> dict:
    out = {}
    for base in dirs:
        base = Path(base)
        if base.exists():
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    out[str(p)] = p.read_bytes()
    return out


def _proposal_file(drain, pid) -> dict:
    for base in drain.files():
        for p in Path(base).rglob(f"*{pid[:8]}*.json"):
            return json.loads(p.read_text())
    raise AssertionError("proposal file not found")


def _post(drain, monkeypatch, payload):
    monkeypatch.setattr(drain.pw.httpx, "post", lambda *a, **kw: _stack_response(payload))


# ── refusals: nothing written ────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [None, "", "   ", "\t\n"])
@pytest.mark.parametrize("live", [False, True])
def test_no_name_or_blank_name_is_refused_before_anything_is_written(drain, monkeypatch, bad, live):
    _post(drain, monkeypatch, {"ok": True})
    p = drain.create()
    drain.approve(p.proposal_id)
    before = _snapshot(drain.files())
    with pytest.raises(ValueError, match="committed_by is required"):
        drain.commit(p.proposal_id, live, committed_by=bad)
    assert _snapshot(drain.files()) == before


def test_omitting_the_name_is_refused_before_anything_is_written(drain, monkeypatch):
    _post(drain, monkeypatch, {"ok": True})
    p = drain.create()
    drain.approve(p.proposal_id)
    before = _snapshot(drain.files())
    with pytest.raises(TypeError, match="committed_by"):
        drain.commit(p.proposal_id, True)
    assert _snapshot(drain.files()) == before


# ── named commits ────────────────────────────────────────────────────────────


def test_dry_run_returns_the_name_and_saves_nothing(drain, monkeypatch):
    p = drain.create()
    drain.approve(p.proposal_id)
    before = _snapshot(drain.files())
    out = drain.commit(p.proposal_id, False, committed_by=f"  {ORDERER} ")
    assert out.committed_by == ORDERER
    assert _snapshot(drain.files()) == before  # no file, no audit event
    assert "committed_by" not in _proposal_file(drain, p.proposal_id)


def test_live_commit_stores_the_name_and_writes_it_as_actor(drain, monkeypatch):
    _post(drain, monkeypatch, {"ok": True, "result": "made-up"})
    p = drain.create()
    drain.approve(p.proposal_id)
    out = drain.commit(p.proposal_id, True, committed_by=ORDERER)
    assert out.status == "committed" and out.committed_by == ORDERER
    assert _proposal_file(drain, p.proposal_id)["committed_by"] == ORDERER
    events = [e for e in drain.trail(p.proposal_id) if e["event_type"] == "committed"]
    assert [e["actor"] for e in events] == [ORDERER]
    # Every event the commit wrote carries the name (creation events keep the
    # bridge as actor: the bridge did create the proposal).
    commit_events = [
        e
        for e in drain.trail(p.proposal_id)
        if e["event_type"] in ("committed", "commit_failed", "chain_broken")
    ]
    assert commit_events and all(e["actor"] == ORDERER for e in commit_events)
    assert drain.verify()[0] is True


def test_failed_commit_names_the_orderer_and_retry_clears_it(drain, monkeypatch):
    _post(drain, monkeypatch, {"ok": False, "error": "made-up refusal"})
    p = drain.create()
    drain.approve(p.proposal_id)
    failed = drain.commit(p.proposal_id, True, committed_by=ORDERER)
    assert failed.status == "commit_failed"
    assert _proposal_file(drain, p.proposal_id)["committed_by"] == ORDERER
    ev = [e for e in drain.trail(p.proposal_id) if e["event_type"] == "commit_failed"]
    assert [e["actor"] for e in ev] == [ORDERER]

    drain.retry(p.proposal_id)
    on_disk = _proposal_file(drain, p.proposal_id)
    assert on_disk["status"] == "approved" and "committed_by" not in on_disk
    armed = [e for e in drain.trail(p.proposal_id) if e["event_type"] == "retry_armed"]
    assert armed[-1]["details"]["prior_committed_by"] == ORDERER

    # The re-armed proposal still passes the tamper check and commits.
    _post(drain, monkeypatch, {"ok": True})
    second = drain.commit(p.proposal_id, True, committed_by="second-made-up-orderer")
    assert second.status == "committed"
    assert _proposal_file(drain, p.proposal_id)["committed_by"] == "second-made-up-orderer"
    assert drain.verify()[0] is True


# ── old shapes ───────────────────────────────────────────────────────────────


def test_a_proposal_filed_in_the_old_shape_still_commits(drain, monkeypatch):
    """A proposal written before this build has no committed_by key, and its
    audit_hash was computed without one. It must still pass the tamper check."""
    _post(drain, monkeypatch, {"ok": True})
    p = drain.create()
    raw = _proposal_file(drain, p.proposal_id)
    assert "committed_by" not in raw
    # The stored hash equals the hash of the old-shape dict (no committed_by),
    # which is what the starting commit's asdict() produced.
    old_shape = {k: v for k, v in asdict(p).items() if k != "committed_by"}
    assert set(old_shape) == set(raw)
    drain.approve(p.proposal_id)
    assert drain.commit(p.proposal_id, True, committed_by=ORDERER).status == "committed"


def test_chain_check_passes_over_old_and_new_events(drain, monkeypatch):
    _post(drain, monkeypatch, {"ok": True})
    old = drain.create()
    drain.approve(old.proposal_id)
    drain.append_old_commit_event(old.proposal_id)  # the pre-build shape: actor "bridge"
    new = drain.create()
    drain.approve(new.proposal_id)
    drain.commit(new.proposal_id, True, committed_by=ORDERER)
    actors = [e["actor"] for e in drain.trail() if e["event_type"] == "committed"]
    assert actors == ["bridge", ORDERER]
    ok, msg = drain.verify()
    assert ok is True, msg


# ── the CLIs ─────────────────────────────────────────────────────────────────


def test_both_clis_require_by_on_commit_with_the_same_help():
    from bridge_core import cli as core_cli
    from openai_bridge import cli as oai_cli

    approve_help = next(o for o in core_cli.cli.commands["approve"].params if o.name == "by").help
    for group in (core_cli.cli, oai_cli.cli):
        by = next(o for o in group.commands["commit"].params if o.name == "by")
        assert by.required is True
        assert by.help == approve_help


@pytest.mark.usefixtures("openai_tmp")
def test_openai_cli_commit_without_by_exits_before_anything_runs(monkeypatch):
    from openai_bridge import cli as oai_cli

    called = []
    monkeypatch.setattr(oai_cli, "commit_pending_write", lambda *a, **k: called.append(1))
    result = CliRunner().invoke(oai_cli.cli, ["commit", "deadbeef"])
    assert result.exit_code != 0 and "--by" in result.output
    assert called == []


def test_show_says_not_recorded_for_an_old_commit_and_names_a_new_one(tmp_path, monkeypatch):
    from openai_bridge import cli as oai_cli

    monkeypatch.setattr(oai_cli, "PENDING_DIR", tmp_path)
    base = {
        "proposal_id": "aaaaaaaa-0000-0000-0000-000000000000",
        "status": "committed",
        "tool": "propose_insight",
        "arguments": {},
    }
    (tmp_path / "aaaaaaaa.json").write_text(json.dumps(base))
    out = CliRunner().invoke(oai_cli.cli, ["show", "aaaaaaaa"]).output
    assert "Commit ordered by: (not recorded)" in out
    newer = {**base, "proposal_id": "bbbbbbbb-0000-0000-0000-000000000000", "committed_by": ORDERER}
    (tmp_path / "bbbbbbbb.json").write_text(json.dumps(newer))
    out = CliRunner().invoke(oai_cli.cli, ["show", "bbbbbbbb"]).output
    assert f"Commit ordered by: {ORDERER}" in out


# ── names that name nobody (HQ's ruling, 2026-12-01: commit only) ────────────


def _nobody_words() -> list[str]:
    from sovereign_stack.handoff import NON_IDENTIFYING_CONSUMERS

    words = sorted(NON_IDENTIFYING_CONSUMERS) + ["bridge"]
    # Every word in three letter cases, with surrounding space.
    return [v for w in words for v in (w, w.upper(), f"  {w.title()} ")]


@pytest.mark.parametrize("live", [False, True])
def test_placeholder_and_bridge_are_refused_for_a_commit_with_nothing_written(
    drain, monkeypatch, live
):
    _post(drain, monkeypatch, {"ok": True})
    p = drain.create()
    drain.approve(p.proposal_id)
    before = _snapshot(drain.files())
    words = _nobody_words()
    assert len(words) == 3 * 14
    for word in words:
        with pytest.raises(ValueError, match="does not name who ordered the commit"):
            drain.commit(p.proposal_id, live, committed_by=word)
    assert _snapshot(drain.files()) == before
    # A real name is accepted.
    out = drain.commit(p.proposal_id, live, committed_by="Made-Up Person")
    assert out.committed_by == "Made-Up Person"


def test_the_placeholder_refusal_now_reaches_approve(drain):
    """Was test_the_placeholder_refusal_is_for_commit_only, which held approve
    accepting "unknown". The owner ruled on 2026-12-01 (R26 A) that approve,
    reject and retry refuse the same names a commit refuses; the full cover is
    tests/test_review_names.py. Needs-revision, which the ruling does not
    name, keeps its present rule."""
    p = drain.create()
    ctx = (drain.ctx,) if hasattr(drain, "ctx") else ()
    with pytest.raises(ValueError, match="does not name who reviewed the proposal"):
        drain.pw.approve_pending_write(*ctx, p.proposal_id, approved_by="unknown")
    out = drain.pw.needs_revision_pending_write(
        *ctx, p.proposal_id, "made-up notes", actor="unknown"
    )
    assert out.status == "needs_revision"


def test_the_placeholder_set_is_imported_not_copied():
    import bridge_core.pending_writes as pw

    from sovereign_stack import handoff

    assert pw.NON_IDENTIFYING_CONSUMERS is handoff.NON_IDENTIFYING_CONSUMERS
