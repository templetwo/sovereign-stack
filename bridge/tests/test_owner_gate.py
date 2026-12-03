"""Phone gate: owner-key approvals (contract 2026-11-02, sections 1 to 7).

ISOLATION. Every test runs against tmp copies of session_tokens.db and of every
pending_writes / audit directory. Nothing here reads or writes ~/.sovereign:

  * session_tokens.DB_PATH            -> tmp_path
  * HOME and SOVEREIGN_ROOT           -> tmp_path (what `Path.home()` callers see)
  * openai_bridge.pending_writes.PENDING_DIR, and the audit paths imported BY
    NAME into openai_bridge.audit / .hash_chain -> tmp_path
  * the grok-xai BridgeContext (a frozen dataclass registered at import) is
    replaced by a copy whose three directories are under tmp_path
  * proposals are synthetic, created through the real create_pending_write

The `phone` fixture asserts all of that BEFORE the first test line runs.

REFUSAL TESTS ARE WRITTEN TO BE ABLE TO FAIL: each request is valid in every
respect except the single thing under test, and each asserts the exact error
code. The mutation proof (which test goes red when which check is stubbed) is
in the commit report, not here.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import arrival_gate as ag  # noqa: E402
import bridge  # noqa: E402
import owner_gate  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SECRET = "test-decide-secret"


# ── environment ──────────────────────────────────────────────────────────────


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Everything the gate touches, redirected under tmp_path, then asserted."""
    import grok_bridge  # noqa: F401  (registers the live context; replaced below)
    import openai_bridge.audit as o_audit
    import openai_bridge.hash_chain as o_chain
    import openai_bridge.pending_writes as o_pw
    from bridge_core import context as bc_context

    sov = tmp_path / ".sovereign"  # == Path.home()/.sovereign, which _SubstrateOps("openai") uses
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SOVEREIGN_ROOT", str(sov))
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    # The approval links need a public address since the owner-everywhere
    # build (2026-12-01); unset, the link routes refuse (test_public_base.py).
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")

    o_dir = sov / "openai_bridge" / "pending_writes"
    o_audit_dir = sov / "openai_bridge" / "audit"
    monkeypatch.setattr(o_pw, "PENDING_DIR", o_dir)
    for mod in (o_chain, o_audit):
        monkeypatch.setattr(mod, "AUDIT_DIR", o_audit_dir)
        monkeypatch.setattr(mod, "AUDIT_LOG", o_audit_dir / "audit.jsonl")

    live_ctx = bc_context.get_context("grok-xai")
    g_root = sov / "grok_bridge"
    grok_ctx = dataclasses.replace(
        live_ctx,
        pending_writes_dir=g_root / "pending_writes",
        audit_dir=g_root / "audit",
        sessions_dir=g_root / "sessions",
    )
    monkeypatch.setitem(bc_context._CONTEXTS, "grok-xai", grok_ctx)

    # The positive control: what the dispatcher will touch is under tmp_path.
    from bridge_core.cli import _SubstrateOps

    for name in ("openai", "grok"):
        pending = Path(_SubstrateOps(name).pending_dir)
        assert str(pending).startswith(str(tmp_path)), f"{name} queue escaped tmp: {pending}"
    assert str(st.DB_PATH).startswith(str(tmp_path))
    assert not str(Path.home() / ".sovereign").startswith(str(tmp_path / "nonexistent"))

    class E:
        pass

    e = E()
    e.ntfy = []

    async def no_ntfy(payload):
        e.ntfy.append(payload)
        return True

    async def fake_tool(tool, args, seat=None):
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "_ntfy_publish", no_ntfy)
    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)

    e.tmp = tmp_path
    e.sov = sov
    e.openai_dir = o_dir
    e.grok_dir = grok_ctx.pending_writes_dir
    e.grok_ctx = grok_ctx
    e.client = TestClient(bridge.app)
    return e


def make_proposal(env, substrate: str, content: str = "a synthetic claim") -> str:
    """A pending proposal through the REAL create_pending_write, tmp paths only."""
    args = {"content": content, "domain": "phone-gate-test", "layer": "hypothesis"}
    if substrate == "openai":
        from openai_bridge.pending_writes import create_pending_write

        p = create_pending_write("propose_insight", args, "test-seat")
    else:
        from bridge_core.pending_writes import create_pending_write

        p = create_pending_write(env.grok_ctx, "propose_insight", args, "test-seat")
    return p.proposal_id


def proposal_file(env, substrate: str, pid: str) -> Path:
    d = env.openai_dir if substrate == "openai" else env.grok_dir
    (match,) = list(d.glob(f"*{pid[:8]}*.json"))
    return match


def read_proposal(env, substrate: str, pid: str) -> dict:
    return json.loads(proposal_file(env, substrate, pid).read_text())


# ── a phone ──────────────────────────────────────────────────────────────────


class Phone:
    """An iPhone: one P-256 key, an arrival, and a pass."""

    def __init__(self, env, scope=("read", "write", "owner"), key=None, pair=True):
        self.env = env
        self.client = env.client
        self.priv = key or ec.generate_private_key(ec.SECP256R1())
        self.x963 = self.priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.pub_b64 = base64.b64encode(self.x963).decode()
        self.key_id = hashlib.sha256(self.x963).hexdigest()[:16]
        self.scope = list(scope)
        self.token = None
        self.token_id = None
        if pair:
            self.pair()

    def arrival_body(self, **over):
        body = {
            "source_instance": "ios-test",
            "seat_description": "pytest phone",
            "requested_scope": self.scope,
            "owner_pubkey": self.pub_b64,
            "key_id": self.key_id,
        }
        body.update(over)
        return body

    def pair(self):
        r = self.client.post("/api/arrival/request", json=self.arrival_body())
        assert r.status_code == 201, r.text
        rid = r.json()["arrival_request_id"]
        exp = int(time.time()) + 600
        d = self.client.post(
            "/api/arrival/decide",
            params={"rid": rid, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid, "approve", exp)},
        )
        assert d.status_code == 200, d.text
        poll = self.client.get(f"/api/arrival/poll/{rid}").json()
        assert poll["status"] == "approved", poll
        self.token, self.token_id, self.poll = poll["session_token"], poll["token_id"], poll
        return poll

    def h(self):
        return {"Authorization": f"Bearer {self.token}"}

    def inbox(self, **params):
        return self.client.get("/api/owner/inbox", headers=self.h(), params=params)

    def nonce(self, substrate, item_id, kind="ring2"):
        return self.client.post(
            "/api/owner/nonce",
            headers=self.h(),
            json={"item_kind": kind, "substrate": substrate, "item_id": item_id},
        )

    def sign(self, n, *, decision, substrate, item_id, payload_hash=None, server_id=None,
             key_id=None, expires=None, priv=None):
        msg = owner_gate.signing_message(
            server_id or n["server_id"],
            key_id or n["key_id"],
            "ring2",
            substrate,
            item_id,
            decision,
            payload_hash or n["payload_hash"],
            n["nonce"],
            expires if expires is not None else n["expires"],
        )
        der = (priv or self.priv).sign(msg, ec.ECDSA(hashes.SHA256()))
        return base64.b64encode(der).decode()

    def body(self, n, *, decision, substrate, item_id, signature=None, **sign_over):
        return {
            "item_kind": "ring2",
            "substrate": substrate,
            "item_id": item_id,
            "decision": decision,
            "nonce": n["nonce"],
            "expires": n["expires"],
            "payload_hash": n["payload_hash"],
            "signature": signature
            or self.sign(n, decision=decision, substrate=substrate, item_id=item_id, **sign_over),
        }

    def decide_raw(self, body):
        return self.client.post("/api/owner/decide", headers=self.h(), json=body)

    def full_decide(self, substrate, item_id, decision="approve"):
        n = self.nonce(substrate, item_id)
        assert n.status_code == 200, n.text
        n = n.json()
        return self.decide_raw(self.body(n, decision=decision, substrate=substrate, item_id=item_id))


@pytest.fixture
def phone(env):
    return Phone(env)


def err(resp):
    j = resp.json()
    assert j.get("ok") is False, j
    assert resp.status_code >= 400
    return j["error"]


def status_of(env, substrate, pid):
    return read_proposal(env, substrate, pid)["status"]


# ── proof the WORKTREE modules loaded ────────────────────────────────────────


def test_worktree_modules_are_the_ones_under_test():
    for mod in (bridge, ag, st, owner_gate):
        print(mod.__name__, mod.__file__)
        assert str(Path(mod.__file__).resolve()).startswith(str(ROOT)), mod.__file__
    assert not str(Path(bridge.__file__).resolve()).startswith(
        str(Path.home() / "sovereign-bridge")
    ) or str(ROOT).startswith(str(Path.home() / "sovereign-bridge"))


# ── contract §2: arrival carries the key ─────────────────────────────────────


def test_arrival_owner_request_without_pubkey_is_refused(env):
    r = env.client.post(
        "/api/arrival/request",
        json={"source_instance": "ios-test", "requested_scope": ["read", "owner"]},
    )
    assert r.status_code == 400, r.text
    assert r.json()["failure_class"] == "owner_key"
    assert "owner" in r.json()["detail"]


def test_arrival_pubkey_without_owner_scope_is_refused(env):
    p = Phone(env, pair=False)
    r = env.client.post(
        "/api/arrival/request", json=p.arrival_body(requested_scope=["read", "write"])
    )
    assert r.status_code == 400, r.text
    assert r.json()["failure_class"] == "owner_key"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b, p: {"key_id": "0" * 16},  # key_id does not match the key
        lambda b, p: {"key_id": p.key_id.upper()},  # not lowercase
        lambda b, p: {"owner_pubkey": base64.b64encode(b"\x04" + b"\x01" * 64).decode()},  # off-curve
        lambda b, p: {"owner_pubkey": base64.b64encode(p.x963[:33]).decode()},  # wrong length
        lambda b, p: {"owner_pubkey": "!!!not-base64!!!"},
        lambda b, p: {"owner_pubkey": p.pub_b64.rstrip("=") },  # unpadded
        lambda b, p: {"key_id": None},  # pubkey without key_id
    ],
)
def test_arrival_bad_key_material_is_refused(env, mutate):
    p = Phone(env, pair=False)
    body = p.arrival_body()
    body.update(mutate(body, p))
    if body.get("key_id") is None:
        body.pop("key_id")
    r = env.client.post("/api/arrival/request", json=body)
    assert r.status_code == 400, r.text
    assert r.json()["failure_class"] == "owner_key"
    # nothing was stored for a refused ask
    with ag._connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM arrival_requests").fetchone()["c"] == 0


def test_unknown_field_is_still_a_422_and_gate_off_is_still_a_404(env, monkeypatch):
    r = env.client.post("/api/arrival/request", json={"owner_key": "x"})
    assert r.status_code == 422
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "false")
    r = env.client.post(
        "/api/arrival/request", json={"requested_scope": ["owner"], "owner_pubkey": "x"}
    )
    assert r.status_code == 404  # the gate decides first; the owner check never answers


def test_pairing_binds_the_key_and_both_consent_surfaces_say_so(env):
    p = Phone(env)
    assert p.poll["scope"] == ["read", "write", "owner"]
    assert p.poll["owner_key_id"] == p.key_id
    row = st.owner_key_state(p.key_id)
    assert row["token_id"] == p.token_id
    assert bytes(row["pubkey_x963"]) == p.x963
    assert row["revoked_at"] is None
    line = f"This phone will be able to approve proposals. Key {p.key_id}."
    # ntfy push
    assert any(line in (n.get("message") or "") for n in env.ntfy)
    # decide page: rendered from a fresh pending request (the first is consumed)
    p2 = Phone(env, pair=False)
    line = f"This phone will be able to approve proposals. Key {p2.key_id}."
    r = env.client.post("/api/arrival/request", json=p2.arrival_body(source_instance="other"))
    rid2 = r.json()["arrival_request_id"]
    exp = int(time.time()) + 600
    page = env.client.get(
        "/api/arrival/decide",
        params={"rid": rid2, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid2, "approve", exp)},
    )
    assert page.status_code == 200 and line in page.text


def test_a_request_without_an_owner_key_shows_no_owner_line(env):
    r = env.client.post("/api/arrival/request", json={"requested_scope": ["read"]})
    rid = r.json()["arrival_request_id"]
    exp = int(time.time()) + 600
    page = env.client.get(
        "/api/arrival/decide",
        params={"rid": rid, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid, "approve", exp)},
    )
    assert "approve proposals" not in page.text
    assert all("approve proposals" not in (n.get("message") or "") for n in env.ntfy)


def test_repairing_the_same_key_moves_it_to_the_new_pass(env):
    first = Phone(env)
    second = Phone(env, key=first.priv, pair=False)
    # a duplicate ask inside 60 s is suppressed; age the first request out of that window
    with ag._connect() as conn:
        conn.execute("UPDATE arrival_requests SET requester_ip='old', created_at='2020-01-01T00:00:00+00:00'")
    second.pair()
    assert st.owner_key_state(first.key_id)["token_id"] == second.token_id
    pid = make_proposal(env, "grok")
    # the old pass lost the key (one live pass per key), the new one works
    assert err(first.inbox()) == "no_owner_key"
    assert second.inbox().status_code == 200
    assert second.full_decide("grok", pid).status_code == 200


def test_an_ask_with_a_different_key_is_its_own_request_never_the_first_row(env):
    """Rewritten 2026-11-11 (Door fix, fault 2). Before: the second key was handed
    the FIRST row's rid with `ask_not_applied` set. Now a different owner key is a
    different ask: its own row, its own push naming its own key, so the tap that
    approves a row can only ever bind that row's key."""
    a = Phone(env, pair=False)
    b = Phone(env, pair=False)
    ra = env.client.post("/api/arrival/request", json=a.arrival_body()).json()
    rb = env.client.post("/api/arrival/request", json=b.arrival_body()).json()
    assert rb["arrival_request_id"] != ra["arrival_request_id"]
    assert "ask_not_applied" not in rb and "pending_key_id" not in rb
    assert ag.get_request(ra["arrival_request_id"])["key_id"] == a.key_id
    assert ag.get_request(rb["arrival_request_id"])["key_id"] == b.key_id
    assert rb["owner_key_id"] == b.key_id
    pushes = [n.get("message") or "" for n in env.ntfy]
    assert any(a.key_id in m for m in pushes) and any(b.key_id in m for m in pushes)
    # The same phone asking again with the same key IS the same ask.
    ra2 = env.client.post("/api/arrival/request", json=a.arrival_body()).json()
    assert ra2["arrival_request_id"] == ra["arrival_request_id"]
    assert ra2["duplicate_of_recent_request"] is True


def test_migration_adds_columns_to_an_existing_old_store(env):
    old = sqlite3.connect(st.DB_PATH)
    old.execute(
        """CREATE TABLE arrival_requests (rid TEXT PRIMARY KEY, code TEXT NOT NULL,
        source_instance TEXT, seat_description TEXT, requested_scope TEXT, granted_scope TEXT,
        ttl_hours INTEGER, status TEXT NOT NULL, created_at TEXT NOT NULL, decided_at TEXT,
        decided_via TEXT, requester_ip TEXT, token_id TEXT, last_poll_at TEXT,
        poll_violations INTEGER NOT NULL DEFAULT 0)"""
    )
    old.commit()
    old.close()
    p = Phone(env)  # a full pairing against the migrated store
    assert p.poll["owner_key_id"] == p.key_id
    with ag._connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(arrival_requests)")}
    assert {"owner_pubkey", "key_id"} <= cols


def test_owner_is_dropped_not_minted_if_the_row_has_no_key(env):
    """Belt and braces: a granted `owner` with no stored key never reaches a pass."""
    r = env.client.post("/api/arrival/request", json={"requested_scope": ["read"]})
    rid = r.json()["arrival_request_id"]
    with ag._connect() as conn:
        conn.execute("UPDATE arrival_requests SET granted_scope='[\"read\",\"owner\"]' WHERE rid=?", (rid,))
    exp = int(time.time()) + 600
    env.client.post("/api/arrival/decide", params={"rid": rid, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid, "approve", exp)})
    poll = env.client.get(f"/api/arrival/poll/{rid}").json()
    assert poll["scope"] == ["read"]
    assert "owner dropped" in poll["owner_note"]


# ── contract §1: the scope ───────────────────────────────────────────────────


def test_owner_scope_maps_to_no_tool():
    assert "owner" in st.GRANTABLE_SCOPES
    assert [t for t, s in st.TOOL_SCOPES.items() if s == "owner"] == []
    for tool in st.TOOL_SCOPES:
        assert st.tool_allowed(tool, ["owner"]) is False, tool


def test_an_owner_only_pass_cannot_reach_any_call_tool(env):
    p = Phone(env, scope=("owner",))
    assert p.poll["scope"] == ["owner"]
    for tool in sorted(st.TOOL_SCOPES):
        r = env.client.post("/api/call", headers=p.h(), json={"tool": tool, "arguments": {}})
        assert r.status_code == 403, (tool, r.status_code, r.text)


def test_session_tokens_stay_refused_on_master_only_routes(env):
    p = Phone(env)
    for method, path, kw in [
        ("post", "/api/admin/tokens/mint", {"json": {"scope": ["read"]}}),
        ("post", "/api/arrival/approve", {"json": {"arrival_request_id": "x"}}),
        ("post", "/api/approval/request", {"json": {"client_id": "c", "redirect_uri": "r"}}),
    ]:
        r = getattr(env.client, method)(path, headers=p.h(), **kw)
        assert r.status_code == 403, (path, r.status_code)


def test_the_master_token_has_no_key_and_cannot_decide(env):
    pid = make_proposal(env, "grok")
    h = {"Authorization": f"Bearer {MASTER}"}
    assert err(env.client.get("/api/owner/inbox", headers=h)) == "no_owner_scope"
    r = env.client.post("/api/owner/nonce", headers=h, json={"item_kind": "ring2", "substrate": "grok", "item_id": pid})
    assert err(r) == "no_owner_scope"
    r = env.client.post("/api/owner/decide", headers=h, json={})
    assert err(r) == "no_owner_scope"
    assert status_of(env, "grok", pid) == "pending"


def test_a_read_write_pass_without_owner_is_refused_even_with_a_key_row(env):
    """The key row is planted so ONLY the missing scope can explain the refusal."""
    p = Phone(env, scope=("read", "write"), pair=False)
    r = env.client.post("/api/arrival/request", json={"requested_scope": ["read", "write"]})
    rid = r.json()["arrival_request_id"]
    exp = int(time.time()) + 600
    env.client.post("/api/arrival/decide", params={"rid": rid, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid, "approve", exp)})
    poll = env.client.get(f"/api/arrival/poll/{rid}").json()
    p.token, p.token_id = poll["session_token"], poll["token_id"]
    assert poll["scope"] == ["read", "write"]
    st.bind_owner_key(p.key_id, p.x963, p.token_id, rid)  # a key IS bound to this pass
    pid = make_proposal(env, "grok")
    assert err(p.inbox()) == "no_owner_scope"
    assert err(p.nonce("grok", pid)) == "no_owner_scope"
    assert err(p.decide_raw({})) == "no_owner_scope"
    assert status_of(env, "grok", pid) == "pending"


def test_an_owner_pass_with_no_key_is_refused(env):
    r = env.client.post("/api/admin/tokens/mint", headers={"Authorization": f"Bearer {MASTER}"}, json={"scope": ["owner"]})
    tok = r.json()["session_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert err(env.client.get("/api/owner/inbox", headers=h)) == "no_owner_key"


def test_an_owner_pass_whose_key_is_revoked_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()  # works while the key is live
    st.revoke_owner_key(phone.key_id)
    assert err(phone.inbox()) == "no_owner_key"
    assert err(phone.nonce("grok", pid)) == "no_owner_key"
    r = phone.decide_raw(phone.body(n, decision="approve", substrate="grok", item_id=pid))
    assert err(r) == "no_owner_key"
    assert status_of(env, "grok", pid) == "pending"


def test_a_revoked_key_cannot_be_paired_again(env):
    p = Phone(env)
    st.revoke_owner_key(p.key_id)
    with ag._connect() as conn:
        conn.execute("UPDATE arrival_requests SET requester_ip='old', created_at='2020-01-01T00:00:00+00:00'")
    r = env.client.post("/api/arrival/request", json=p.arrival_body())
    assert r.status_code == 400 and "revoked" in r.json()["detail"]


def test_a_dead_pass_is_unauthorized(phone):
    st.revoke(token_id=phone.token_id)
    r = phone.inbox()
    assert r.status_code == 403 and r.json()["error"] == "unauthorized"


# ── contract §4: the inbox ───────────────────────────────────────────────────


def test_inbox_reports_substrates_items_and_a_payload_the_phone_can_check(phone, env):
    g = make_proposal(env, "grok", "grok claim é ü")  # non-ASCII on purpose
    o = make_proposal(env, "openai", "openai claim")
    j = phone.inbox().json()
    assert j["server_id"] == st.get_server_id() and len(j["server_id"]) == 16
    assert j["key_id"] == phone.key_id
    by = {s["name"]: s for s in j["substrates"]}
    assert by["grok"] == {"name": "grok", "status": "ok", "decidable": True, "pending": 1, "error": None}
    assert by["openai"]["pending"] == 1 and by["openai"]["decidable"] is True
    assert by["antigravity"]["decidable"] is False and by["antigravity"]["status"] == "unmeasured"
    assert by["antigravity"]["pending"] is None  # absent is not zero
    assert {i["item_id"] for i in j["items"]} == {g, o}
    assert j["coverage"] == {"shown": 2, "total_pending": 2, "truncated": False}
    for it in j["items"]:
        assert it["payload_canonical"].isascii()
        assert hashlib.sha256(it["payload_canonical"].encode()).hexdigest() == it["payload_hash"]
        parsed = json.loads(it["payload_canonical"])
        assert parsed["tool"] == "record_insight" == it["tool"]
        assert it["status"] == "pending" and it["decidable"] is True
        assert it["source_instance"] == "test-seat"
        # arguments EXACTLY as commit would send them
        assert parsed["arguments"]["source_instance"] == "test-seat"
        assert "original_timestamp" in parsed["arguments"]


def test_inbox_payload_matches_what_commit_would_send(phone, env):
    """payload_canonical is built by the same function commit uses, per substrate."""
    pid = make_proposal(env, "grok")
    from bridge_core.pending_writes import Proposal, build_commit_arguments

    p = Proposal.from_dict(read_proposal(env, "grok", pid))
    expected = json.dumps(
        {"tool": p.commit_target, "arguments": build_commit_arguments(env.grok_ctx, p)},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    (it,) = phone.inbox().json()["items"]
    assert it["payload_canonical"] == expected


def test_inbox_limit_and_truncation_are_stated(phone, env):
    for i in range(3):
        make_proposal(env, "grok", f"claim {i}")
    j = phone.inbox(limit=2).json()
    assert j["coverage"] == {"shown": 2, "total_pending": 3, "truncated": True}
    assert len(j["items"]) == 2
    assert phone.inbox(limit=9999).json()["coverage"]["shown"] == 3


def test_an_unreadable_queue_is_unmeasured_never_zero(phone, env, monkeypatch):
    make_proposal(env, "openai")
    real = owner_gate._ops

    def flaky(name):
        if name == "openai":
            raise RuntimeError("queue gone")
        return real(name)

    monkeypatch.setattr(owner_gate, "_ops", flaky)
    j = phone.inbox().json()
    row = {s["name"]: s for s in j["substrates"]}["openai"]
    assert row["status"] == "unmeasured" and row["pending"] is None
    assert "queue gone" in row["error"]


def test_only_pending_items_are_listed(phone, env):
    a = make_proposal(env, "grok", "a")
    b = make_proposal(env, "grok", "b")
    from bridge_core.cli import _SubstrateOps

    _SubstrateOps("grok").approve(a, "someone-else")
    assert [i["item_id"] for i in phone.inbox().json()["items"]] == [b]


# ── contract §5/§6: nonce and decision ───────────────────────────────────────


@pytest.mark.parametrize("substrate", ["grok", "openai"])
def test_happy_path_approve_reads_back_and_never_commits(phone, env, substrate):
    pid = make_proposal(env, substrate)
    r = phone.full_decide(substrate, pid, "approve")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ok"] is True and j["item_id"] == pid
    assert j["status"] == "approved" and j["reviewed_by"] == f"owner_key:{phone.key_id}"
    d = read_proposal(env, substrate, pid)  # the store, read back independently
    assert d["status"] == "approved" and d["reviewed_by"] == f"owner_key:{phone.key_id}"
    assert d["commit_result"] is None  # approve is NOT commit
    assert phone.inbox().json()["items"] == []


@pytest.mark.parametrize("substrate", ["grok", "openai"])
def test_happy_path_deny_rejects(phone, env, substrate):
    pid = make_proposal(env, substrate)
    r = phone.full_decide(substrate, pid, "deny")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "rejected"
    d = read_proposal(env, substrate, pid)
    assert d["status"] == "rejected"
    assert d["reviewed_by"] == f"owner_key:{phone.key_id}"
    assert d["revision_notes"] == "denied from phone"


def test_wrong_key_signature_is_refused(phone, env):
    """Every field correct; the signature is by a DIFFERENT valid P-256 key."""
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    other = ec.generate_private_key(ec.SECP256R1())
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid, priv=other)
    assert err(phone.decide_raw(body)) == "bad_signature"
    assert status_of(env, "grok", pid) == "pending"


def test_signature_over_a_different_decision_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    sig = phone.sign(n, decision="deny", substrate="grok", item_id=pid)
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid, signature=sig)
    assert err(phone.decide_raw(body)) == "bad_signature"
    assert status_of(env, "grok", pid) == "pending"


def test_signature_for_another_server_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid, server_id="f" * 16)
    assert err(phone.decide_raw(body)) == "bad_signature"


def test_malformed_signature_is_refused_not_an_error(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    for junk in ("not base64 !!", base64.b64encode(b"nope").decode()):
        n = phone.nonce("grok", pid).json()
        body = phone.body(n, decision="approve", substrate="grok", item_id=pid, signature=junk)
        assert err(phone.decide_raw(body)) == "bad_signature"


def test_a_failed_signature_spends_the_nonce(phone, env):
    """No retry on the same nonce, even with the CORRECT signature."""
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    bad = phone.body(n, decision="approve", substrate="grok", item_id=pid, priv=ec.generate_private_key(ec.SECP256R1()))
    assert err(phone.decide_raw(bad)) == "bad_signature"
    good = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(good)) == "bad_nonce"
    assert status_of(env, "grok", pid) == "pending"


def test_a_replayed_nonce_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    assert phone.decide_raw(body).status_code == 200
    assert err(phone.decide_raw(body)) == "bad_nonce"


def test_an_unknown_nonce_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    n2 = dict(n, nonce="0" * 32)
    body = phone.body(n2, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "bad_nonce"


def test_an_expired_nonce_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    past = int(time.time()) - 5
    with st._connect() as conn:
        conn.execute("UPDATE owner_nonces SET expires = ? WHERE nonce = ?", (past, n["nonce"]))
    n = dict(n, expires=past)  # a signature that is valid for the stored expiry
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "nonce_expired"
    assert status_of(env, "grok", pid) == "pending"


def test_a_nonce_for_another_item_is_refused(phone, env):
    a = make_proposal(env, "grok", "a")
    b = make_proposal(env, "grok", "b")
    n = phone.nonce("grok", a).json()
    # a correctly signed decision on B using A's nonce
    body = phone.body(n, decision="approve", substrate="grok", item_id=b)
    assert err(phone.decide_raw(body)) == "nonce_mismatch"
    assert status_of(env, "grok", b) == "pending"


def test_a_nonce_issued_to_another_key_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    with st._connect() as conn:
        conn.execute("UPDATE owner_nonces SET key_id = ? WHERE nonce = ?", ("1" * 16, n["nonce"]))
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "nonce_mismatch"


def test_a_different_expires_than_the_nonce_was_issued_with_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    n2 = dict(n, expires=n["expires"] + 3600)  # signed consistently with the lie
    body = phone.body(n2, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "nonce_mismatch"


def test_a_tampered_payload_is_refused(phone, env):
    """The phone signed what the nonce said; the proposal was edited afterwards."""
    pid = make_proposal(env, "grok", "original text")
    n = phone.nonce("grok", pid).json()
    path = proposal_file(env, "grok", pid)
    d = json.loads(path.read_text())
    d["arguments"]["content"] = "EDITED after the nonce"
    path.write_text(json.dumps(d))
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)  # signed over the ORIGINAL hash
    assert err(phone.decide_raw(body)) == "payload_changed"
    assert status_of(env, "grok", pid) == "pending"


def test_a_client_claiming_a_different_hash_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    n2 = dict(n, payload_hash="a" * 64)
    body = phone.body(n2, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "payload_changed"


def test_antigravity_is_visible_but_not_decidable(phone, env):
    qdir = env.sov / "antigravity_connector" / "pending_writes"
    qdir.mkdir(parents=True)
    (qdir / "x_abcdef12.json").write_text(json.dumps({"proposal_id": str(uuid.uuid4()), "status": "pending"}))
    j = phone.inbox().json()
    row = {s["name"]: s for s in j["substrates"]}["antigravity"]
    assert row["decidable"] is False and row["status"] == "unmeasured" and row["pending"] is None
    assert all(i["substrate"] != "antigravity" for i in j["items"])
    pid = str(uuid.uuid4())
    # no nonce can be issued for it ...
    assert err(phone.nonce("antigravity", pid)) == "not_decidable"
    # ... and a nonce planted in the store (bound to this key, validly signed) still cannot decide
    n = {"server_id": st.get_server_id(), "key_id": phone.key_id, "nonce": "c" * 32,
         "expires": int(time.time()) + 60, "payload_hash": "d" * 64}
    with st._connect() as conn:
        conn.execute(
            "INSERT INTO owner_nonces (nonce,key_id,item_kind,substrate,item_id,payload_hash,expires,created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (n["nonce"], phone.key_id, "ring2", "antigravity", pid, n["payload_hash"], n["expires"], "now"),
        )
    body = phone.body(n, decision="approve", substrate="antigravity", item_id=pid)
    assert err(phone.decide_raw(body)) == "not_decidable"


def test_unknown_items_and_glob_shaped_ids_are_refused(phone, env):
    make_proposal(env, "grok")
    for item_id in (str(uuid.uuid4()), "*", "????????", "../../etc/passwd", "a" * 300):
        assert err(phone.nonce("grok", item_id)) == "unknown_item", item_id
    assert err(phone.nonce("bogus", str(uuid.uuid4()))) == "unknown_item"
    assert err(phone.nonce("grok", str(uuid.uuid4()), kind="thread")) == "unknown_item"


def test_an_item_that_is_no_longer_pending_is_refused(phone, env):
    pid = make_proposal(env, "grok")
    n = phone.nonce("grok", pid).json()
    from bridge_core.cli import _SubstrateOps

    _SubstrateOps("grok").approve(pid, "hq-other")  # decided elsewhere after the nonce
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "not_pending"
    assert read_proposal(env, "grok", pid)["reviewed_by"] == "hq-other"
    assert err(phone.nonce("grok", pid)) == "not_pending"


def test_a_pending_decision_cannot_revoke_an_approval(phone, env):
    """deny must never reach the revoke edge: an approved item is not_pending."""
    pid = make_proposal(env, "grok")
    from bridge_core.cli import _SubstrateOps

    _SubstrateOps("grok").approve(pid, "hq-other")
    assert err(phone.nonce("grok", pid)) == "not_pending"
    assert status_of(env, "grok", pid) == "approved"


def test_nonce_cap_per_key(phone, env):
    pid = make_proposal(env, "grok")
    for _ in range(owner_gate.MAX_LIVE_NONCES_PER_KEY):
        assert phone.nonce("grok", pid).status_code == 200
    assert err(phone.nonce("grok", pid)) == "rate_limited"


def test_server_id_is_stable_and_pinned_in_every_response(phone, env):
    pid = make_proposal(env, "grok")
    sid = st.get_server_id()
    assert phone.inbox().json()["server_id"] == sid
    assert phone.nonce("grok", pid).json()["server_id"] == sid
    assert st.get_server_id() == sid


def test_bad_bodies_fail_closed(phone, env):
    pid = make_proposal(env, "grok")
    r = phone.client.post("/api/owner/decide", headers=phone.h(), content=b"not json")
    assert err(r) == "bad_request"
    n = phone.nonce("grok", pid).json()
    body = phone.body(n, decision="maybe", substrate="grok", item_id=pid)
    assert err(phone.decide_raw(body)) == "bad_request"
    body = phone.body(n, decision="approve", substrate="grok", item_id=pid)
    body["expires"] = str(n["expires"])
    assert err(phone.decide_raw(body)) == "bad_request"
    assert status_of(env, "grok", pid) == "pending"


def test_an_unexpected_exception_is_a_500_never_an_ok(phone, env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(owner_gate, "inbox", boom)
    r = phone.inbox()
    assert r.status_code == 500 and r.json() == {"ok": False, "error": "server_error"}


def test_the_signing_message_is_the_contract_bytes():
    m = owner_gate.signing_message("S", "K", "ring2", "grok", "I", "approve", "H", "N", 123)
    assert m == b"sovstack-gate-v2\nS\nK\nring2\ngrok\nI\napprove\nH\nN\n123"
