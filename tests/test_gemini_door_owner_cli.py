"""The owner's off switch for the Gemini door (the Gemini door tidy-up of 2026-12-07).

`python -m gemini_bridge.cli list | revoke <family-prefix> | revoke-all`,
modelled on clients/claude_bridge/cli.py. Every form prints the root folder
it acts on before it acts.

The families here are made by the door's own minting functions
(_mint_token_pair, _refresh_in_place, revoke_family) on a scratch root laid
out as the door lays out its own: <root>/gemini_bridge/oauth/{codes,tokens,
refresh,approvals}, <root>/gemini_bridge/oauth_clients.json and the audit
folder <root>/gemini_bridge/audit. One family is active, one has been
refreshed, one was already revoked and one has expired (minted with the
door's clock set 40 days back).

What a revoke must leave true, each held below: every access pass of the
family is refused by load_valid_access; an exchange of its refresh pass
answers invalid_grant; a NEW sign-in still works and needs the owner's tap
again; the client registry is untouched; nothing outside
<root>/gemini_bridge/oauth/ is written or removed, except the door's own
audit file door_calls.jsonl, which gains one owner_revoke row per family
ended (the brief asked for that row; it is the one named exception).

Two tests run the command as a subprocess under `env -i`, because the door's
storage folders are bound at import: an in-process patch cannot show that the
command uses the same root as the door (SOVEREIGN_ROOT, else ~/.sovereign).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.parse
from datetime import timedelta
from pathlib import Path

import pytest
from gemini_bridge import cli, mcp_http, oauth

REPO = Path(__file__).resolve().parent.parent
G_CALLBACK = "https://oauth-redirect.googleusercontent.com/r/gemini-app-test"
AG_CALLBACK = "https://antigravity.google/oauth-callback"
ROW_FIELDS = {"time_eastern", "event", "tool", "ring", "outcome", "held", "family", "mode"}


# ── the scratch root, laid out as the door's own ────────────────────────────


def _bind_store(monkeypatch, root: Path) -> None:
    g = root / "gemini_bridge"
    o = g / "oauth"
    for name in ("codes", "tokens", "refresh", "approvals"):
        (o / name).mkdir(parents=True, exist_ok=True)
        (o / name).chmod(0o700)
    # The modes the door's own import sets, so a subprocess importing it
    # changes no mode outside oauth/.
    o.chmod(0o700)
    g.chmod(0o700)
    monkeypatch.setattr(oauth, "_GEMINI_DIR", g)
    monkeypatch.setattr(oauth, "_OAUTH_DIR", o)
    monkeypatch.setattr(oauth, "_CODES_DIR", o / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", o / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", o / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", o / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", g / "oauth_clients.json")


def _bind_audit(monkeypatch, root: Path) -> None:
    import gemini_bridge
    from bridge_core import context as bc_context
    from bridge_core.context import BridgeContext

    g = root / "gemini_bridge"
    ctx = BridgeContext(
        substrate="gemini-google",
        pending_writes_dir=g / "pending_writes",
        audit_dir=g / "audit",
        sessions_dir=g / "sessions",
        ring_1_tools=gemini_bridge.RING_1_TOOLS,
        ring_2_tools=gemini_bridge.RING_2_TOOLS,
        commit_targets=gemini_bridge.COMMIT_TARGETS,
    )
    monkeypatch.setitem(bc_context._CONTEXTS, "gemini-google", ctx)


def _fam(prefix: str) -> str:
    return prefix + secrets.token_hex(16)[len(prefix) :]


def _make_families(monkeypatch) -> dict:
    """Four families, by the door's own functions. The expired one is minted
    LAST, because every mint prunes expired records first."""
    oauth._save_clients(
        {
            "gemini-client-app": {
                "client_id": "gemini-client-app",
                "client_name": "Gemini app test",
                "redirect_uris": [G_CALLBACK],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            },
            "gemini-client-ag": {
                "client_id": "gemini-client-ag",
                "client_name": "Antigravity test",
                "redirect_uris": [AG_CALLBACK],
                "registered_by": "dcr",
                "client_id_issued_at": 2,
            },
        }
    )
    fams = {
        "active": _fam("aa11"),
        "refreshed": _fam("aa22"),
        "revoked": _fam("bb33"),
        "expired": _fam("cc44"),
    }
    out = {"fams": fams, "access": {}, "refresh": {}, "client": {}}

    def mint(kind, client):
        pair = oauth._mint_token_pair(
            client, "ring1", oauth.CANONICAL_RESOURCE, fams[kind], "2026-12-07T12:00:00+00:00"
        )
        out["access"][kind] = [pair["access_token"]]
        out["refresh"][kind] = pair["refresh_token"]
        out["client"][kind] = client

    mint("active", "gemini-client-app")
    mint("refreshed", "gemini-client-ag")
    rt = out["refresh"]["refreshed"]
    again = oauth._refresh_in_place(rt, oauth._load_record("refresh", rt))
    out["access"]["refreshed"].append(again["access_token"])
    mint("revoked", "gemini-client-app")
    assert oauth.revoke_family(fams["revoked"]) == 2
    real_now = oauth._now
    monkeypatch.setattr(oauth, "_now", lambda: real_now() - timedelta(days=40))
    mint("expired", "gemini-client-ag")
    monkeypatch.setattr(oauth, "_now", real_now)
    # Positive controls: the two live families really are live now.
    for kind in ("active", "refreshed"):
        for a in out["access"][kind]:
            assert oauth.load_valid_access(a) is not None, kind
    assert all(oauth._load_record("access", a) for a in out["access"]["expired"])
    assert oauth._load_record("refresh", out["refresh"]["revoked"])["status"] == "revoked"
    return out


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _bind_store(monkeypatch, root)
    _bind_audit(monkeypatch, root)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)
    made = _make_families(monkeypatch)
    made["root"] = root
    return made


# ── helpers: what changed on disk, the token route, the audit rows ──────────


def _snapshot(root: Path) -> dict:
    snap = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            snap[rel] = ("dir", oct(p.stat().st_mode & 0o777))
        else:
            data = p.read_bytes()
            snap[rel] = ("file", oct(p.stat().st_mode & 0o777), hashlib.sha256(data).hexdigest())
    return snap


AUDIT_FILE = "gemini_bridge/audit/door_calls.jsonl"


def _changes_outside_oauth(before: dict, after: dict) -> set[str]:
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    return {
        k
        for k in changed
        if not k.startswith("gemini_bridge/oauth/") and k not in (AUDIT_FILE, "gemini_bridge/audit")
    }


def _audit_rows(root: Path) -> list[dict]:
    p = root / AUDIT_FILE
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _run(handler, scope, body=b""):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(msg):
        sent.append(msg)

    asyncio.run(handler(scope, receive, send))
    return sent


def _scope(method="POST", path="/gemini/oauth/token", query=""):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 5000),
    }


def _body(sent) -> bytes:
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _exchange_refresh(refresh_token: str, client_id: str) -> tuple[int, dict]:
    form = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
    ).encode()
    sent = _run(oauth.handle_token, _scope(), form)
    return sent[0]["status"], json.loads(_body(sent))


def _main(capsys, *argv) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def _secrets_of(store) -> list[str]:
    values = [a for kind in store["access"].values() for a in kind]
    values += list(store["refresh"].values())
    values += list(store["fams"].values())
    values += ["gemini-client-app", "gemini-client-ag"]
    return values


# ── list ─────────────────────────────────────────────────────────────────────


def test_t1_list_prints_the_root_first_and_one_row_per_family(store, capsys):
    code, out, _ = _main(capsys, "list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == f"root: {store['root']}"
    assert lines[1] == f"store: {store['root'] / 'gemini_bridge' / 'oauth'}"
    rows = {fam[:12]: line for fam in store["fams"].values() for line in lines if fam[:12] in line}
    assert len(rows) == 4
    fams = store["fams"]
    assert "Gemini app test" in rows[fams["active"][:12]]
    assert "Antigravity test" in rows[fams["refreshed"][:12]]
    assert rows[fams["active"][:12]].rstrip().endswith("active")
    assert rows[fams["refreshed"][:12]].rstrip().endswith("active")
    assert rows[fams["revoked"][:12]].rstrip().endswith("revoked")
    assert rows[fams["expired"][:12]].rstrip().endswith("expired")
    assert "never" in rows[fams["active"][:12]]
    assert "never" not in rows[fams["refreshed"][:12]]
    assert "4 families" in out


def test_t1_list_never_prints_a_pass_a_full_family_id_or_a_client_id(store, capsys):
    _, out, err = _main(capsys, "list")
    for value in _secrets_of(store):
        assert value not in out and value not in err, value
    # A file name under tokens/ or refresh/ IS a pass; no such path is printed.
    assert "/tokens/" not in out and "/refresh/" not in out


def test_t1_list_changes_nothing(store, capsys):
    before = _snapshot(store["root"])
    _main(capsys, "list")
    assert _snapshot(store["root"]) == before


def test_t1_a_client_name_cannot_put_control_characters_on_the_owners_screen(store, capsys):
    clients = oauth._load_clients()
    clients["gemini-client-app"]["client_name"] = "\x1b[2J\x1b[31mevil\x07" + "x" * 500 + "\n"
    oauth._save_clients(clients)
    _, out, _ = _main(capsys, "list")
    assert "\x1b" not in out and "\x07" not in out
    row = next(line for line in out.splitlines() if store["fams"]["active"][:12] in line)
    assert "evil" in row and len(row) < 200


# ── revoke <family-prefix> ──────────────────────────────────────────────────


def test_t1_revoke_one_family_ends_it_and_only_it(store, capsys):
    fams = store["fams"]
    before = _snapshot(store["root"])
    clients_before = (store["root"] / "gemini_bridge" / "oauth_clients.json").read_bytes()
    code, out, err = _main(capsys, "revoke", fams["active"][:6])
    assert code == 0, (out, err)
    lines = out.splitlines()
    assert lines[0] == f"root: {store['root']}"
    assert lines[1] == f"store: {store['root'] / 'gemini_bridge' / 'oauth'}"
    assert f"revoked family {fams['active'][:12]}: 2 records ended" in out
    for value in _secrets_of(store):
        assert value not in out, value
    # Every access pass of the family is refused; its refresh answers invalid_grant.
    assert all(oauth.load_valid_access(a) is None for a in store["access"]["active"])
    status, body = _exchange_refresh(store["refresh"]["active"], store["client"]["active"])
    assert (status, body["error"]) == (400, "invalid_grant")
    # The other live family is untouched.
    assert all(oauth.load_valid_access(a) for a in store["access"]["refreshed"])
    status, _ = _exchange_refresh(store["refresh"]["refreshed"], store["client"]["refreshed"])
    assert status == 200
    # The registry is untouched, and nothing outside oauth/ moved but the audit file.
    assert (store["root"] / "gemini_bridge" / "oauth_clients.json").read_bytes() == clients_before
    assert _changes_outside_oauth(before, _snapshot(store["root"])) == set()
    rows = _audit_rows(store["root"])
    assert [(r["event"], r["family"], r["outcome"]) for r in rows] == [
        ("owner_revoke", fams["active"][:12], "revoked")
    ]
    assert set(rows[0]) == ROW_FIELDS


@pytest.mark.parametrize("prefix", ["", "aa", "zz", "AA11", "aa1x"])
def test_t1_a_prefix_matching_none_or_many_changes_nothing_and_says_so(store, capsys, prefix):
    before = _snapshot(store["root"])
    code, out, _ = _main(capsys, "revoke", prefix)
    assert code != 0
    assert "nothing changed" in out
    assert out.splitlines()[0] == f"root: {store['root']}"
    assert _snapshot(store["root"]) == before
    for value in _secrets_of(store):
        assert value not in out, value


def test_t1_two_matches_are_named_by_their_twelve_characters_only(store, capsys):
    code, out, _ = _main(capsys, "revoke", "aa")
    assert code != 0 and "2 families start with" in out
    assert store["fams"]["active"][:12] in out and store["fams"]["refreshed"][:12] in out


def test_t1_revoking_an_already_revoked_family_changes_nothing_and_says_so(store, capsys):
    before = _snapshot(store["root"])
    code, out, _ = _main(capsys, "revoke", store["fams"]["revoked"][:8])
    assert code != 0
    assert "nothing changed" in out
    assert _snapshot(store["root"]) == before


def test_t1_revoking_an_expired_family_tombstones_its_refresh_pass(store, capsys):
    code, out, _ = _main(capsys, "revoke", store["fams"]["expired"][:8])
    assert code == 0, out
    rec = oauth._load_record("refresh", store["refresh"]["expired"])
    assert rec["status"] == "revoked"
    assert all(oauth._load_record("access", a) is None for a in store["access"]["expired"])


# ── revoke-all ───────────────────────────────────────────────────────────────


def test_t1_revoke_all_ends_every_family_and_counts(store, capsys):
    before = _snapshot(store["root"])
    clients_before = (store["root"] / "gemini_bridge" / "oauth_clients.json").read_bytes()
    code, out, err = _main(capsys, "revoke-all")
    assert code == 0, (out, err)
    assert out.splitlines()[0] == f"root: {store['root']}"
    # active: 1 access + 1 refresh; refreshed: 2 access + 1 refresh;
    # expired: 1 access + 1 refresh; revoked: nothing left to end.
    assert "revoke-all: 3 families ended, 7 records ended" in out
    for value in _secrets_of(store):
        assert value not in out, value
    for kind in store["fams"]:
        assert all(oauth.load_valid_access(a) is None for a in store["access"][kind])
        status, body = _exchange_refresh(store["refresh"][kind], store["client"][kind])
        assert (status, body["error"]) == (400, "invalid_grant"), kind
        assert oauth._load_record("refresh", store["refresh"][kind])["status"] == "revoked"
    assert not list((store["root"] / "gemini_bridge" / "oauth" / "tokens").iterdir())
    assert (store["root"] / "gemini_bridge" / "oauth_clients.json").read_bytes() == clients_before
    assert _changes_outside_oauth(before, _snapshot(store["root"])) == set()
    rows = _audit_rows(store["root"])
    assert sorted(r["family"] for r in rows) == sorted(
        store["fams"][k][:12] for k in ("active", "refreshed", "expired")
    )
    assert all(r["event"] == "owner_revoke" and set(r) == ROW_FIELDS for r in rows)


def test_t1_revoke_all_twice_ends_nothing_the_second_time(store, capsys):
    _main(capsys, "revoke-all")
    before = _snapshot(store["root"])
    code, out, _ = _main(capsys, "revoke-all")
    assert code == 0
    assert "revoke-all: 0 families ended, 0 records ended" in out
    assert _snapshot(store["root"]) == before


def test_t1_revoke_all_ends_a_record_that_carries_no_family(store, capsys):
    # The door refuses such a record and cannot mint one (the Gemini door tidy-up of 2026-12-07); one
    # made by hand is still listed and ended by the owner's command.
    import secrets as _s
    from datetime import timedelta as _td

    now = oauth._now()
    access, refresh = _s.token_hex(32), "gbr_" + _s.token_urlsafe(32)
    base = {
        "client_id": "gemini-client-app",
        "substrate": oauth.SUBSTRATE,
        "scope": "ring1",
        "audience": oauth.CANONICAL_RESOURCE,
        "family_id": "",
        "issued_at": now.isoformat(),
        "expires_at": (now + _td(hours=1)).isoformat(),
    }
    oauth._save_record("access", access, {**base, "token_type": "access"})
    oauth._save_record("refresh", refresh, {**base, "token_type": "refresh", "status": "active"})
    assert oauth.load_valid_access(access) is None
    _, out, _ = _main(capsys, "list")
    assert "(none)" in out
    code, out, _ = _main(capsys, "revoke-all")
    assert code == 0
    # active 2, refreshed 3, expired 2, the family-less pair 2; nothing was
    # minted here, so the expired family was not pruned.
    assert "revoke-all: 4 families ended, 9 records ended" in out
    assert oauth._load_record("access", access) is None
    assert oauth._load_record("refresh", refresh)["status"] == "revoked"
    status, body = _exchange_refresh(refresh, "gemini-client-app")
    assert (status, body["error"]) == (400, "invalid_grant")


# ── after a revoke: a new sign-in works, and only with the owner's tap ───────


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def _stub_tap(monkeypatch, *, approved: bool, asked: list):
    async def request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        asked.append(client_id)
        return {"approval_id": "apr_" + secrets.token_urlsafe(24), "code": code}

    async def confirm(aid):
        return {"approved": approved}

    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "dummy-loopback-value")
    monkeypatch.setattr(oauth, "_bridge_approval_request", request)
    monkeypatch.setattr(oauth, "_bridge_approval_confirm", confirm)


def _sign_in(client_id: str, callback: str) -> int | dict:
    verifier, challenge = _pkce()
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": callback,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    sent = _run(
        oauth.handle_authorize, _scope(method="GET", path="/gemini/oauth/authorize", query=q)
    )
    assert sent[0]["status"] == 200
    aid = re.search(rb'name="approval_id" value="([^"]*)"', _body(sent)).group(1).decode()
    form = urllib.parse.urlencode(
        {
            "action": "approve",
            "approval_id": aid,
            "client_id": client_id,
            "redirect_uri": callback,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    ).encode()
    sent = _run(oauth.handle_authorize, _scope(path="/gemini/oauth/authorize"), form)
    if sent[0]["status"] != 200:
        return sent[0]["status"]
    loc = html.unescape(
        re.search(rb'http-equiv="refresh" content="0;url=([^"]*)"', _body(sent)).group(1).decode()
    )
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)["code"][0]
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": callback,
            "client_id": client_id,
        }
    ).encode()
    sent = _run(oauth.handle_token, _scope(), form)
    assert sent[0]["status"] == 200, _body(sent)
    return json.loads(_body(sent))


def test_t1_after_revoke_all_a_new_sign_in_needs_the_tap_and_then_works(store, capsys, monkeypatch):
    _main(capsys, "revoke-all")
    asked: list = []
    _stub_tap(monkeypatch, approved=False, asked=asked)
    assert _sign_in("gemini-client-app", G_CALLBACK) == 403
    assert asked == ["gemini-client-app"]
    _stub_tap(monkeypatch, approved=True, asked=asked)
    tokens = _sign_in("gemini-client-app", G_CALLBACK)
    assert asked == ["gemini-client-app", "gemini-client-app"]
    assert oauth.load_valid_access(tokens["access_token"]) is not None
    assert tokens["refresh_token"] != store["refresh"]["active"]


# ── the command reports what it could not do ────────────────────────────────


def test_t1_a_revoke_that_left_a_live_pass_says_so_and_fails(store, capsys, monkeypatch):
    monkeypatch.setattr(oauth, "revoke_family", lambda family_id: 0)
    code, out, err = _main(capsys, "revoke", store["fams"]["active"][:8])
    assert code != 0
    assert "still live" in out + err
    code, out, err = _main(capsys, "revoke-all")
    assert code != 0
    assert "still live" in out + err


def test_t1_an_audit_failure_does_not_undo_the_revoke(store, capsys, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("audit down")

    monkeypatch.setattr(mcp_http, "audit_owner_revoke", broken)
    code, out, err = _main(capsys, "revoke", store["fams"]["active"][:8])
    assert code == 0
    assert all(oauth.load_valid_access(a) is None for a in store["access"]["active"])
    assert "audit row" in err and "RuntimeError" in err


def test_t1_times_are_shown_in_the_owners_zone_when_owner_json_names_one(store, capsys):
    (store["root"] / "owner.json").write_text(json.dumps({"timezone": "Asia/Tokyo"}))
    _, out, _ = _main(capsys, "list")
    assert "times in Asia/Tokyo" in out
    (store["root"] / "owner.json").write_text(json.dumps({"timezone": "Not/AZone"}))
    _, out, _ = _main(capsys, "list")
    assert "times in UTC" in out


# ── as a subprocess: the same root as the door, and no reinstall needed ──────


def _env(home: Path, root: Path | None) -> dict:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "TMPDIR": "/private/tmp" if Path("/private/tmp").is_dir() else "/tmp",
        "SCRIBE_BOOT_GREETING": "off",
        "SOVEREIGN_BRIDGE_URL": "http://127.0.0.1:9",
        "GEMINI_DOOR_BASE_URL": "http://127.0.0.1:9",
        "PYTHONPATH": os.pathsep.join(str(REPO / p) for p in ("src", "clients", "bridge")),
    }
    if root is not None:
        env["SOVEREIGN_ROOT"] = str(root)
    return env


def _cli(env: dict, *argv) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "gemini_bridge.cli", *argv],
        env=env,
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("how", ["SOVEREIGN_ROOT", "HOME"])
def test_t1_the_command_runs_as_a_module_on_the_doors_own_root(tmp_path, monkeypatch, how):
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "elsewhere" if how == "SOVEREIGN_ROOT" else home / ".sovereign"
    _bind_store(monkeypatch, root)
    made = _make_families(monkeypatch)
    env = _env(home, root if how == "SOVEREIGN_ROOT" else None)
    before = _snapshot(tmp_path)

    listed = _cli(env, "list")
    assert listed.returncode == 0, listed.stderr
    assert listed.stdout.splitlines()[0] == f"root: {root}"
    assert "4 families" in listed.stdout
    for value in _secrets_of(made):
        assert value not in listed.stdout + listed.stderr

    ended = _cli(env, "revoke-all")
    assert ended.returncode == 0, ended.stderr
    assert ended.stdout.splitlines()[0] == f"root: {root}"
    assert "revoke-all: 3 families ended, 7 records ended" in ended.stdout
    for kind in made["fams"]:
        assert all(oauth.load_valid_access(a) is None for a in made["access"][kind])
        status, body = _exchange_refresh(made["refresh"][kind], made["client"][kind])
        assert (status, body["error"]) == (400, "invalid_grant")
    after = _snapshot(tmp_path)
    prefix = os.path.relpath(root, tmp_path) + "/"
    rebased_before = {k[len(prefix) :]: v for k, v in before.items() if k.startswith(prefix)}
    rebased_after = {k[len(prefix) :]: v for k, v in after.items() if k.startswith(prefix)}
    assert _changes_outside_oauth(rebased_before, rebased_after) == set()
    outside_root = {
        k
        for k in set(before) | set(after)
        if not k.startswith(prefix) and before.get(k) != after.get(k)
    }
    assert outside_root == set(), outside_root
    rows = _audit_rows(root)
    assert len(rows) == 3 and all(set(r) == ROW_FIELDS for r in rows)


# ── a store with no sign-ins at all is said out loud (a wrong root looks so) ──


def test_t1_revoke_all_on_a_store_with_no_sign_ins_says_so_and_fails(tmp_path, monkeypatch, capsys):
    # A mistyped SOVEREIGN_ROOT gives an empty store (the door's import creates
    # its folders there). "0 families ended" with exit 0 would read as done.
    root = tmp_path / "typo"
    _bind_store(monkeypatch, root)
    _bind_audit(monkeypatch, root)
    code, out, _ = _main(capsys, "revoke-all")
    assert code == 1
    assert out.splitlines()[0] == f"root: {root}"
    assert "holds no sign-ins" in out and "check the root" in out
    code, out, _ = _main(capsys, "list")
    assert code == 0
    assert "holds no sign-ins" in out and "check the root" in out
