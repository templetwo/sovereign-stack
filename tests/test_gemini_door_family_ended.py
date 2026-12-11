"""An ended family stays ended (the Gemini door tidy-up of 2026-12-07).

Part 1 (note N7 of the tidy-1 result). The owner's command runs in its own
process and the server may be answering a refresh of the same family at that
moment: the server loads the refresh record, the owner's revoke marks it
revoked, the server saves its copy back as active and mints an access pass.
No lock is taken (this code runs inside the process that serves every door).
Instead revoke_family FIRST writes a per-family marker,
<oauth>/ended/<sha256 of the family id>, and the door checks it at every use:
load_valid_access refuses a pass of a marked family, and the refresh grant
refuses before it mints and checks again after its own save, undoing what it
minted if the marker appeared meanwhile. The interleaving is run here in one
process, by patching the server's save so the owner's revoke runs just before
it.

Part 2 (note N8). A record with an empty or missing family id is no pass: the
door and the refresh grant refuse it, and _mint_token_pair refuses to make one.
The owner's command still lists and ends one made by hand (held in
test_gemini_door_owner_cli.py).
"""

from __future__ import annotations

import hashlib
import json
import stat

import pytest
from gemini_bridge import cli, oauth

from tests.test_gemini_door_owner_cli import (
    _bind_audit,
    _bind_store,
    _exchange_refresh,
    _main,
    _make_families,
)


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


def _ended_dir(store):
    return store["root"] / "gemini_bridge" / "oauth" / "ended"


def _row(out: str, family_id: str) -> str:
    return next(line for line in out.splitlines() if family_id[:12] in line)


def _refresh_racing_the_owner(monkeypatch, capsys, store, kind, *, before):
    """Run one refresh of the family `kind` with the owner's
    `revoke <prefix>` interleaved just before the server's save of `before`
    ("access": the new access pass; "refresh": the refresh record write-back).
    The server's load has already happened by then. Returns (status, body,
    owner's exit code, owner's output)."""
    fam = store["fams"][kind]
    real_save = oauth._save_record
    owner = {}

    def save(record_kind, token, data):
        if record_kind == before and not owner:
            owner["code"], owner["out"], _ = _main(capsys, "revoke", fam[:8])
        return real_save(record_kind, token, data)

    monkeypatch.setattr(oauth, "_save_record", save)
    status, body = _exchange_refresh(store["refresh"][kind], store["client"][kind])
    monkeypatch.setattr(oauth, "_save_record", real_save)
    assert owner, "the owner's revoke never ran inside the refresh"
    return status, body, owner["code"], owner["out"]


# ── part 1: the race ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("before", ["access", "refresh"])
def test_t1c_a_refresh_racing_the_owners_revoke_does_not_survive_it(
    store, monkeypatch, capsys, before
):
    fam = store["fams"]["active"]
    status, body, owner_code, owner_out = _refresh_racing_the_owner(
        monkeypatch, capsys, store, "active", before=before
    )
    # The owner's command reported done.
    assert owner_code == 0, owner_out
    assert f"revoked family {fam[:12]}" in owner_out
    assert "NOT DONE" not in owner_out
    # The server's refresh answered invalid_grant, and what it minted is refused.
    assert (status, body["error"]) == (400, "invalid_grant"), body
    assert "access_token" not in body
    for path in (store["root"] / "gemini_bridge" / "oauth" / "tokens").glob("*.json"):
        assert json.loads(path.read_text()).get("family_id") != fam
    assert all(oauth.load_valid_access(a) is None for a in store["access"]["active"])
    # Another refresh answers invalid_grant; list shows the family revoked.
    status, body = _exchange_refresh(store["refresh"]["active"], store["client"]["active"])
    assert (status, body["error"]) == (400, "invalid_grant")
    _, out, _ = _main(capsys, "list")
    assert _row(out, fam).rstrip().endswith("revoked")
    # The other live family is untouched.
    assert all(oauth.load_valid_access(a) for a in store["access"]["refreshed"])


def test_t1c_without_the_servers_second_look_the_marker_still_holds(store, monkeypatch, capsys):
    # As if the server stopped between its save and its second look: the
    # write-back stands on disk (an active refresh record, a new access pass),
    # and the marker alone keeps both dead.
    monkeypatch.setattr(oauth, "_undo_refresh_if_ended", lambda *a, **k: False)
    status, body, owner_code, _ = _refresh_racing_the_owner(
        monkeypatch, capsys, store, "active", before="access"
    )
    assert owner_code == 0
    assert status == 200  # the server answered before it could look again
    assert oauth._load_record("refresh", store["refresh"]["active"])["status"] == "active"
    assert oauth._load_record("access", body["access_token"]) is not None
    assert oauth.load_valid_access(body["access_token"]) is None
    status, again = _exchange_refresh(store["refresh"]["active"], store["client"]["active"])
    assert (status, again["error"]) == (400, "invalid_grant")
    _, out, _ = _main(capsys, "list")
    assert _row(out, store["fams"]["active"]).rstrip().endswith("revoked")
    # And the owner's command, run again, reports done (the marker is there).
    code, out, _ = _main(capsys, "revoke-all")
    assert code == 0 and "NOT DONE" not in out


def test_t1c_the_revoke_route_writes_the_marker_too(store):
    import asyncio
    import urllib.parse

    fam = store["fams"]["refreshed"]
    form = urllib.parse.urlencode({"token": store["access"]["refreshed"][0]}).encode()
    sent = []

    async def receive():
        return {"type": "http.request", "body": form, "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "method": "POST", "path": "/gemini/oauth/revoke", "headers": []}
    asyncio.run(oauth.handle_revoke(scope, receive, send))
    assert sent[0]["status"] == 200
    assert oauth.family_ended(fam)


# ── part 1: the marker itself ───────────────────────────────────────────────


def test_t1c_revoke_family_writes_the_marker_first(store, monkeypatch):
    fam = store["fams"]["active"]
    seen = {}
    real_unlink = type(_ended_dir(store)).unlink

    def unlink(self, *a, **k):
        seen.setdefault("marked_before_first_delete", oauth.family_ended(fam))
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(type(_ended_dir(store)), "unlink", unlink)
    assert oauth.revoke_family(fam) == 2
    assert seen["marked_before_first_delete"] is True


def test_t1c_the_marker_name_folder_and_modes(store):
    fam = store["fams"]["active"]
    oauth.revoke_family(fam)
    folder = _ended_dir(store)
    names = [p.name for p in folder.iterdir()]
    marker = hashlib.sha256(fam.encode()).hexdigest()
    assert marker in names
    for name in names:
        assert fam not in name and fam[:12] not in name
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / marker).stat().st_mode) == 0o600
    assert (folder / marker).read_bytes() == b""


def test_t1c_a_marker_for_one_family_changes_nothing_for_another(store):
    oauth.revoke_family(store["fams"]["active"])
    assert all(oauth.load_valid_access(a) for a in store["access"]["refreshed"])
    status, body = _exchange_refresh(store["refresh"]["refreshed"], store["client"]["refreshed"])
    assert status == 200 and oauth.load_valid_access(body["access_token"])
    assert not oauth.family_ended(store["fams"]["refreshed"])


def test_t1c_a_marked_family_is_refused_even_with_its_records_put_back(store):
    # A write-back can leave the records looking live; the marker decides.
    fam = store["fams"]["active"]
    access = store["access"]["active"][0]
    saved_access = oauth._load_record("access", access)
    saved_refresh = oauth._load_record("refresh", store["refresh"]["active"])
    oauth.revoke_family(fam)
    oauth._save_record("access", access, saved_access)
    oauth._save_record("refresh", store["refresh"]["active"], saved_refresh)
    assert oauth.load_valid_access(access) is None
    status, body = _exchange_refresh(store["refresh"]["active"], store["client"]["active"])
    assert (status, body["error"]) == (400, "invalid_grant")


def test_t1c_an_unreadable_marker_folder_refuses_rather_than_admits(store, monkeypatch, tmp_path):
    # Fail closed: if the door cannot tell whether a family was ended (here the
    # marker folder is a regular file, so a look inside it fails with an error
    # other than "not found"), it treats the family as ended.
    not_a_folder = tmp_path / "plain-file"
    not_a_folder.write_text("")
    monkeypatch.setattr(oauth, "_ended_dir", lambda: not_a_folder)
    assert oauth.family_ended(store["fams"]["refreshed"]) is True
    assert all(oauth.load_valid_access(a) is None for a in store["access"]["refreshed"])


# ── part 2: no family id, no pass ────────────────────────────────────────────


def test_t1c_a_pass_mint_without_a_family_is_refused():
    for bad in ("", None):
        with pytest.raises(ValueError, match="family"):
            oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, bad)


@pytest.mark.parametrize("family", ["", None, "missing", 7])
def test_t1c_a_record_without_a_family_is_refused_by_the_door_and_the_refresh(store, family):
    import secrets
    from datetime import timedelta

    now = oauth._now()
    access = secrets.token_hex(32)
    refresh = "gbr_" + secrets.token_urlsafe(32)
    base = {
        "client_id": "gemini-client-app",
        "substrate": oauth.SUBSTRATE,
        "scope": "ring1",
        "audience": oauth.CANONICAL_RESOURCE,
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
    }
    if family != "missing":
        base["family_id"] = family
    oauth._save_record("access", access, {**base, "token_type": "access"})
    oauth._save_record("refresh", refresh, {**base, "token_type": "refresh", "status": "active"})
    assert oauth.load_valid_access(access) is None
    assert oauth.is_valid_oauth_token(access) is False
    status, body = _exchange_refresh(refresh, "gemini-client-app")
    assert (status, body["error"]) == (400, "invalid_grant")


def test_t1c_the_command_counts_a_marked_family_as_ended_not_live(store, capsys):
    fam = store["fams"]["active"]
    oauth.revoke_family(fam)
    assert cli._still_live([fam]) == []
