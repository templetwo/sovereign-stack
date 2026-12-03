"""Phone gate addendum 1: `committable` on inbox items, and the owner-key revoke CLI.

Reuses the isolating `env` / `phone` fixtures of test_owner_gate (every
pending_writes dir and the token DB under tmp_path; the openai module constant
PENDING_DIR and Path.home() both point at tmp). Refusal tests are valid in every
respect except the thing under test; the mutation proof is in the commit report.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import owner_gate
import owner_keys_cli
import session_tokens as st
from test_owner_gate import (  # noqa: F401  (fixtures + helpers)
    Phone,
    env,
    err,
    make_proposal,
    phone,
    proposal_file,
    read_proposal,
    status_of,
)

SUBSTRATES = ("openai", "grok")


def make_witness(env, substrate: str, content: str = "a witnessed claim") -> str:
    """A pending CRITICAL proposal whose stored compass result is WITNESS, filed
    through the REAL create_pending_write."""
    args = {"content": content, "domain": "phone-gate-test", "layer": "hypothesis"}
    if substrate == "openai":
        from openai_bridge.pending_writes import create_pending_write

        p = create_pending_write("propose_insight", args, "test-seat", compass_check_result="WITNESS")
    else:
        from bridge_core.pending_writes import create_pending_write

        p = create_pending_write(
            env.grok_ctx, "propose_insight", args, "test-seat", compass_check_result="WITNESS"
        )
    return p.proposal_id


def item_for(phone, pid):
    (it,) = [i for i in phone.inbox().json()["items"] if i["item_id"] == pid]
    return it


def snapshot(env) -> dict:
    out = {}
    for root in (env.sov, env.tmp):
        for f in sorted(root.rglob("*")):
            if f.is_file() and f.suffix != ".db" and "session_tokens" not in f.name:
                out[str(f)] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


# ── A. committable ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("substrate", SUBSTRATES)
def test_a_critical_witness_proposal_is_not_committable_and_names_the_compass(phone, env, substrate):
    pid = make_witness(env, substrate)
    assert status_of(env, substrate, pid) == "pending"
    it = item_for(phone, pid)
    assert it["committable"] is False
    assert it["commit_blockers"], it
    assert any("compass" in b.lower() for b in it["commit_blockers"]), it["commit_blockers"]


@pytest.mark.parametrize("substrate", SUBSTRATES)
def test_a_clean_low_risk_proposal_is_committable_with_no_blockers(phone, env, substrate):
    pid = make_proposal(env, substrate)
    it = item_for(phone, pid)
    assert it["committable"] is True
    assert it["commit_blockers"] == []


@pytest.mark.parametrize("substrate", SUBSTRATES)
def test_a_precondition_that_raises_gives_null_and_one_blocker(phone, env, substrate, monkeypatch):
    pid = make_proposal(env, substrate)

    def boom(*a, **k):
        raise RuntimeError("secret internals must not leak")

    if substrate == "openai":
        import openai_bridge.pending_writes as pw
    else:
        import bridge_core.pending_writes as pw
    monkeypatch.setattr(pw, "_precondition_check", boom)
    it = item_for(phone, pid)
    assert it["committable"] is None
    assert it["commit_blockers"] == ["commit check could not run: RuntimeError"]


@pytest.mark.parametrize("substrate", SUBSTRATES)
def test_computing_committable_writes_nothing(phone, env, substrate):
    pid = make_witness(env, substrate)
    make_proposal(env, substrate)
    before = snapshot(env)
    assert before, "positive control: the snapshot must see the queue files"
    for _ in range(3):
        assert phone.inbox().status_code == 200
    assert snapshot(env) == before
    assert read_proposal(env, substrate, pid)["status"] == "pending"  # not flipped to approved


@pytest.mark.parametrize("substrate", SUBSTRATES)
def test_payload_hash_does_not_cover_the_new_fields(phone, env, substrate):
    pid = make_witness(env, substrate)
    it = item_for(phone, pid)
    assert hashlib.sha256(it["payload_canonical"].encode()).hexdigest() == it["payload_hash"]
    assert "committable" not in it["payload_canonical"]
    assert "commit_blockers" not in it["payload_canonical"]
    # and the nonce's bound hash equals the inbox hash
    assert phone.nonce(substrate, pid).json()["payload_hash"] == it["payload_hash"]


@pytest.mark.parametrize("substrate", SUBSTRATES)
@pytest.mark.parametrize("decision,expected", [("approve", "approved"), ("deny", "rejected")])
def test_decide_still_works_on_an_uncommittable_item(phone, env, substrate, decision, expected):
    pid = make_witness(env, substrate)
    assert item_for(phone, pid)["committable"] is False
    r = phone.full_decide(substrate, pid, decision)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == expected
    assert status_of(env, substrate, pid) == expected


# ── B. owner-key revoke CLI ──────────────────────────────────────────────────


def test_cli_list_shows_the_key_and_no_key_bytes(phone, env, capsys):
    assert owner_keys_cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert phone.key_id in out and phone.token_id in out
    assert phone.pub_b64 not in out and "revoked_at" in out


def test_cli_revoke_sets_revoked_at_and_revokes_the_bound_pass(phone, env, capsys):
    assert st.owner_key_state(phone.key_id)["revoked_at"] is None
    assert owner_keys_cli.main(["revoke", phone.key_id]) == 0
    assert st.owner_key_state(phone.key_id)["revoked_at"]
    (tok,) = [t for t in st.list_tokens(include_dead=True) if t["token_id"] == phone.token_id]
    assert tok["status"] == "revoked"


def test_cli_revoke_of_an_unknown_key_exits_nonzero_and_changes_nothing(phone, env, capsys):
    assert owner_keys_cli.main(["revoke", "0" * 16]) != 0
    assert owner_keys_cli.main(["revoke", "not-a-key"]) != 0
    assert st.owner_key_state(phone.key_id)["revoked_at"] is None
    assert phone.inbox().status_code == 200


def test_a_revoked_keys_pass_is_then_refused_by_the_inbox(phone, env):
    assert phone.inbox().status_code == 200
    assert owner_keys_cli.main(["revoke", phone.key_id]) == 0
    r = phone.inbox()
    assert r.status_code >= 400
    assert r.json()["ok"] is False
    assert r.status_code == 401 or r.json()["error"] in ("no_owner_key", "unauthorized")


def test_cli_revoke_is_idempotent_and_a_second_phone_is_untouched(env):
    a, b = Phone(env), Phone(env)
    assert owner_keys_cli.main(["revoke", a.key_id]) == 0
    assert owner_keys_cli.main(["revoke", a.key_id]) == 0
    assert a.inbox().status_code >= 400
    assert b.inbox().status_code == 200
