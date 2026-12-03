# ruff: noqa: F811  (pytest fixtures imported by name are parameters below)
"""Approve, reject and retry refuse the names a commit refuses (both drains).

Since the commit orderer build (2026-12-01) a commit from a proposal queue
refuses a name that names nobody: the house's placeholder words
(handoff.NON_IDENTIFYING_CONSUMERS, "unknown", "test" and the rest). Approve,
reject and retry still accepted one. The owner ruled on 2026-12-01 that they
refuse the same names, with the same list: one list in one place
(sovereign_stack.handoff), checked by one function (bridge_core's
_require_named_reviewer), never a copy.

Needs-revision is not one of the three the ruling names and keeps its present
rule (the narrower reading of the ruling).

Offline: every store is a temporary folder (the fixtures of
test_commit_orderer), httpx.post is replaced, names are made up.
"""

from __future__ import annotations

import pytest

from tests.test_commit_orderer import (  # noqa: F401  (fixtures)
    _post,
    _proposal_file,
    _snapshot,
    core_ctx,
    drain,
    openai_tmp,
)

REAL = "made-up-reviewer"


def _nobody_words() -> list[str]:
    from sovereign_stack.handoff import NON_IDENTIFYING_CONSUMERS

    words = sorted(NON_IDENTIFYING_CONSUMERS)
    # Every word in three letter cases, with surrounding space: the commit's
    # own comparison is after strip and lower.
    return [v for w in words for v in (w, w.upper(), f"  {w.title()} ")]


def _ctx(drain):
    return (drain.ctx,) if hasattr(drain, "ctx") else ()


def _approve(drain, pid, name):
    return drain.pw.approve_pending_write(*_ctx(drain), pid, approved_by=name)


def _reject(drain, pid, name):
    return drain.pw.reject_pending_write(*_ctx(drain), pid, "made-up reason", rejected_by=name)


def _retry(drain, pid, name):
    return drain.pw.retry_pending_write(*_ctx(drain), pid, actor=name)


def _failed_proposal(drain, monkeypatch):
    _post(drain, monkeypatch, {"ok": False, "error": "made-up refusal"})
    p = drain.create()
    drain.approve(p.proposal_id)
    assert drain.commit(p.proposal_id, True, committed_by="made-up-orderer").status == (
        "commit_failed"
    )
    return p


def test_approve_refuses_every_placeholder_with_nothing_written(drain):
    p = drain.create()
    before = _snapshot(drain.files())
    words = _nobody_words()
    assert len(words) == 3 * 13
    for word in words:
        with pytest.raises(ValueError, match="does not name who"):
            _approve(drain, p.proposal_id, word)
    assert _snapshot(drain.files()) == before
    assert _approve(drain, p.proposal_id, REAL).reviewed_by == REAL


def test_reject_refuses_every_placeholder_with_nothing_written(drain):
    p = drain.create()
    before = _snapshot(drain.files())
    for word in _nobody_words():
        with pytest.raises(ValueError, match="does not name who"):
            _reject(drain, p.proposal_id, word)
    assert _snapshot(drain.files()) == before
    out = _reject(drain, p.proposal_id, REAL)
    assert out.status == "rejected" and out.reviewed_by == REAL


def test_retry_refuses_every_placeholder_with_nothing_written(drain, monkeypatch):
    p = _failed_proposal(drain, monkeypatch)
    before = _snapshot(drain.files())
    for word in _nobody_words():
        with pytest.raises(ValueError, match="does not name who"):
            _retry(drain, p.proposal_id, word)
    assert _snapshot(drain.files()) == before
    assert _retry(drain, p.proposal_id, REAL).status == "approved"
    assert _proposal_file(drain, p.proposal_id)["status"] == "approved"


def test_blank_names_keep_their_old_refusal(drain):
    p = drain.create()
    for bad in (None, "", "   "):
        with pytest.raises(ValueError, match="approved_by is required"):
            _approve(drain, p.proposal_id, bad)


def test_the_word_bridge_is_still_a_commit_only_refusal(drain):
    """The commit's other refused name, the old fixed actor "bridge", is not
    a placeholder word; the ruling names the list, so review keeps accepting
    it (the narrower reading)."""
    p = drain.create()
    assert _approve(drain, p.proposal_id, "bridge").reviewed_by == "bridge"


def test_one_list_and_one_check_in_one_place():
    import bridge_core.pending_writes as core
    import openai_bridge.pending_writes as oai

    from sovereign_stack import handoff

    # One list: the review check reads the very object the handoff store uses.
    assert core.NON_IDENTIFYING_CONSUMERS is handoff.NON_IDENTIFYING_CONSUMERS
    assert not hasattr(oai, "NON_IDENTIFYING_CONSUMERS")
    # One check: the openai drain calls bridge_core's function, not a copy.
    assert oai._require_named_reviewer is core._require_named_reviewer
    # The commit's orderer rule is built on the same check.
    with pytest.raises(ValueError, match="does not name who ordered the commit"):
        core._require_orderer("Unknown")
