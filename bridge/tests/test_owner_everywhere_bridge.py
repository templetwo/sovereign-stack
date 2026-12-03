"""The owner everywhere, the bridge's half (the owner-everywhere build, 2026-12-01).

The bridge's token errors, gate texts, arrival instructions, approval notes,
receipt notes, seat-identity refusals and the watchman's phone line name the
owner through owner_text.py (the Stack's one reader, guarded). The rule:

  * with THIS owner's values (name "Anthony", house "the Temple of Two",
    he/him/his) each text equals the text on the starting commit 6796640,
    byte for byte: the old texts are pinned below, copied from that commit.
    ONE DELIBERATE CHANGE SINCE: the two protected-record refusals speak of
    the owner's protected records and no longer name kinds of people (patch
    2.0.1, the owner's ruling of 2026-12-02), for every owner, so they are
    not in the table of old texts; their new words are pinned with a made-up
    owner and with none in PROTECTED_201 below, and
    test_the_2_0_1_protected_refusals_read_in_their_new_words holds them;
  * with a made-up owner it carries that owner's words;
  * with no owner set it names nobody.

Item 8 of the build (no test reads the real owner settings) is proved for
this suite at the end of the file.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "watchman"))
import approval_gate as apg  # noqa: E402
import arrival_gate as ag  # noqa: E402
import bridge  # noqa: E402
import seat_identity as si  # noqa: E402
import session_tokens as st  # noqa: E402
import spool_writer as sw  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SECRET = "test-decide-secret"

HIS = {
    "SOVEREIGN_OWNER_NAME": "Anthony",
    "SOVEREIGN_HOUSE_NAME": "the Temple of Two",
    "SOVEREIGN_OWNER_PRONOUNS": "he/him/his",
    "SOVEREIGN_HOUSE_URL": "https://github.com/templetwo",
}
MADE_UP = {
    "SOVEREIGN_OWNER_NAME": "Mara Quill",
    "SOVEREIGN_HOUSE_NAME": "the Lantern House",
    "SOVEREIGN_OWNER_PRONOUNS": "she/her/her",
}
OWNER_ENV = (
    "SOVEREIGN_OWNER_NAME",
    "SOVEREIGN_HOUSE_NAME",
    "SOVEREIGN_OWNER_PRONOUNS",
    "SOVEREIGN_HOUSE_URL",
)
FORBIDDEN = ("Anthony", "Vasquez", "Temple of Two", "templetwo")
TAIL = " The stack itself is reachable — GET /api/heartbeat will confirm."

# ── the texts on the starting commit 6796640, as his values must reproduce ──
OLD = {
    "token.expired": "This session token has expired. Ask Anthony for a fresh grant." + TAIL,
    "token.revoked": "This session token was revoked. Ask Anthony for a fresh grant." + TAIL,
    "token.unknown": (
        "Unknown session token. It may predate a store reset — ask Anthony for a fresh grant."
        + TAIL
    ),
    "arrival.instructions": (
        "Tell Anthony your code is '<CODE>' in the conversation, then poll GET "
        "/api/arrival/poll/<RID> every 5s. Once he approves, collect the token within "
        "15 minutes of his decision: after that the approval expires and releases nothing."
    ),
    "si.probe_watch": (
        "post_fix_verify(mode='status') names '../../hq/seats/registry', which is not a "
        "watch id. A watch id is ONE path segment — the stack interpolates it into "
        "<ROOT>/post_fix/watches/<watch_id>.json — so anything carrying a separator or a "
        "`..` is addressing a file outside the watch store, and seat identity does not "
        "reach there. Note this refuses traversals that stay INSIDE the sovereign root "
        "too: `../../hq/seats/registry` would land on Anthony's seat registry."
    ),
    "si.probe_command": (
        "post_fix_verify probes of type 'command' run commands, and a command runs as "
        "this bridge does — it can enact policy, rewrite the seat registry, or delete "
        "files. Governance is Anthony's, so a seat may not reach it through a probe "
        "wrapper either. This refusal does not depend on whether POST_FIX_ALLOW_COMMAND "
        "is set on the host: a boundary that holds only while another component is "
        "configured a certain way is not a boundary."
    ),
    "si.deny_governance": (
        "is governance-shaped (policies, protected records, thread resolution by match, "
        "retirement, session lifecycle, tokens/grants, audit) and is denied to seat "
        "identity. All studio seats are trusted; governance is still Anthony's alone, "
        "and being trusted is not being him."
    ),
    "spool.phone_line": (
        "The watchman notices, classifies, proposes. It never enacts, never texts Anthony "
        "(his phone is an HQ-and-him channel), never writes the Stack chronicle. An "
        "'urgent' line here is the escalation ceiling — the HQ seat relays."
    ),
    "arrival.note": (
        "Notification delivery failed or is unconfigured — the request still exists; "
        "Anthony can approve from HQ."
    ),
    "approval.note": (
        "Notification delivery failed or is unconfigured — the request still exists, but "
        "there is no admin-approve fallback for the connector path (phone-tap only, HQ "
        "ruling #6). Anthony must reach his ntfy app directly."
    ),
    "arrival.receipt_note": "the tap on Anthony's phone (or HQ admin call) IS the human decision",
    "approval.receipt_note": "the tap on Anthony's phone IS the human decision",
}


# ── patch 2.0.1: the two protected refusals in their new words ────────────
# Pinned exactly, with the made-up owner (MADE_UP) and with no owner set. The
# unreadable-index tail is built through the seat route; its full texts are
# pinned in test_seat_protected.py::test_the_unreadable_index_refusal_names_the_owner_through_the_reader.
PROTECTED_201 = {
    "made_up": (
        "Tool 'inspect_claim' was asked for a record designated protected. Mara Quill's "
        "protected records are reserved to her and are never returned to a seat, by any "
        "tool, under any id or prefix of one. This is not a scope you can be granted."
    ),
    "none": (
        "Tool 'inspect_claim' was asked for a record designated protected. The owner's "
        "protected records are reserved to them and are never returned to a seat, by any "
        "tool, under any id or prefix of one. This is not a scope you can be granted."
    ),
}


def gone_words() -> tuple[str, ...]:
    """Plain words the 2.0.1 refusals no longer carry, built at run time from
    pieces so this file does not spell the removed wording."""
    return ("chil" + "d", "fam" + "ily", "ki" + "ds")


def _set_owner(monkeypatch, env: dict) -> None:
    for key in OWNER_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bridge.example")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)

    async def ntfy_fails(payload):
        return False  # so the "notification failed" notes are shown

    monkeypatch.setattr(bridge, "_ntfy_publish", ntfy_fails)
    recorded = []

    async def fake_tool(tool, args, seat=None):
        recorded.append((tool, args))
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    with TestClient(bridge.app) as c:
        c.recorded = recorded
        yield c


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _token_detail(monkeypatch, status: str) -> str:
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setattr(st, "resolve", lambda token: {"status": status})
    with pytest.raises(HTTPException) as caught:
        bridge.check_auth("Bearer " + st.TOKEN_PREFIX + "x" * 48, allow_session=True)
    assert caught.value.status_code == 403
    return caught.value.detail


def _fresh_seat_identity(monkeypatch):
    """A fresh copy of seat_identity, executed under the owner the test set,
    for _DENY_DETAIL (built once at import)."""
    name = "seat_identity__owner_probe"
    spec = importlib.util.spec_from_file_location(name, si.__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _direct_texts(monkeypatch, tmp_path) -> dict:
    out = {}
    for status in ("expired", "revoked", "unknown"):
        out[f"token.{status}"] = _token_detail(monkeypatch, status)
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "st.db")
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    created = ag.create_request("seat-x", "desc", ["read"], 1, "1.2.3.4")
    out["arrival.instructions"] = (
        created["instructions"]
        .replace(created["code"], "<CODE>")
        .replace(created["arrival_request_id"], "<RID>")
    )
    out["si.protected"] = si.protected_call_refusal(
        "inspect_claim", {"claim_id": "a" * 64}, si.ProtectedIndex(frozenset({"a" * 64}), frozenset())
    )[1]
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    watch = si.probe_call_refusal(
        "post_fix_verify", {"mode": "status", "watch_id": "../../hq/seats/registry"}
    )[1]
    out["si.probe_watch"] = watch.replace(str(si.sovereign_root().resolve()), "<ROOT>").replace(
        str(si.sovereign_root()), "<ROOT>"
    )
    out["si.probe_command"] = si.probe_call_refusal(
        "post_fix_verify", {"probes": [{"type": "command"}]}
    )[1]
    out["si.deny_governance"] = _fresh_seat_identity(monkeypatch)._DENY_DETAIL["governance"]
    latest = sw.render_latest({"sweep_id": "x", "finished_at": "t"})
    out["spool.phone_line"] = [ln for ln in latest.splitlines() if "never enacts" in ln][0]
    return out


def _route_texts(client) -> dict:
    out = {}
    req = client.post(
        "/api/arrival/request",
        json={"source_instance": "claude-test", "seat_description": "pytest seat"},
    )
    assert req.status_code == 201, req.text
    out["arrival.note"] = req.json()["note"]
    rid = req.json()["arrival_request_id"]
    exp = int(time.time()) + 600
    client.post(
        "/api/arrival/decide",
        params={"rid": rid, "action": "approve", "exp": exp, "sig": ag.sign_decide(rid, "approve", exp)},
    )
    client.get(f"/api/arrival/poll/{rid}")
    out["arrival.receipt_note"] = [a for t, a in client.recorded if t == "record_insight"][0][
        "verified_by"
    ][0]["note"]

    ap = client.post(
        "/api/approval/request",
        json={"client_id": "claude-ai", "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
              "requester_ip": "9.9.9.9"},
        headers=_auth(MASTER),
    )
    assert ap.status_code == 201, ap.text
    out["approval.note"] = ap.json()["note"]
    aid = ap.json()["approval_id"]
    client.post(
        "/api/approval/decide",
        params={"aid": aid, "action": "approve", "exp": exp, "sig": apg.sign_decide(aid, "approve", exp)},
    )
    before = len(client.recorded)
    assert client.post(
        "/api/approval/confirm", json={"approval_id": aid}, headers=_auth(MASTER)
    ).status_code == 200
    # The confirm's provenance write is fire-and-forget (bridge.py FIX 2), so
    # wait for it. LIMIT, set by the owner-everywhere builder 2026-12-01: 5 s,
    # because the detached write in this suite lands in milliseconds (measured
    # on this machine: it is there on the first look), and the bridge's own
    # wait_for bound on that write is 20 s; reached, the test fails below on
    # the missing write rather than hanging.
    deadline = time.monotonic() + 5
    while len(client.recorded) == before and time.monotonic() < deadline:
        time.sleep(0.01)
    out["approval.receipt_note"] = [a for t, a in client.recorded[before:] if t == "record_insight"][
        0
    ]["verified_by"][0]["note"]
    return out


# ── the reader's words, three owners ────────────────────────────────────────


def test_his_values_read_exactly_as_on_the_starting_commit(monkeypatch, tmp_path, client):
    _set_owner(monkeypatch, HIS)
    texts = {**_direct_texts(monkeypatch, tmp_path), **_route_texts(client)}
    for key, old in OLD.items():
        if key == "protected.unreadable_tail":
            continue  # tested through the seat path in test_seat_protected.py
        assert texts[key] == old, key


def test_a_made_up_owner_reads_as_their_own(monkeypatch, tmp_path, client):
    _set_owner(monkeypatch, MADE_UP)
    texts = {**_direct_texts(monkeypatch, tmp_path), **_route_texts(client)}
    for key, text in texts.items():
        assert not [w for w in FORBIDDEN if w in text], key
        assert "Mara Quill" in text, key
    assert "Once she approves, collect the token within 15 minutes of her decision" in (
        texts["arrival.instructions"]
    )
    assert "Mara Quill's protected records are reserved to her and are never returned" in (
        texts["si.protected"]
    )
    assert "being trusted is not being her." in texts["si.deny_governance"]
    assert "(her phone is an HQ-and-her channel)" in texts["spool.phone_line"]
    assert "Mara Quill must reach her ntfy app directly." in texts["approval.note"]


def test_with_no_owner_set_the_texts_name_nobody(monkeypatch, tmp_path, client):
    _set_owner(monkeypatch, {})
    texts = {**_direct_texts(monkeypatch, tmp_path), **_route_texts(client)}
    for key, text in texts.items():
        assert not [w for w in FORBIDDEN if w in text], key
    assert texts["token.expired"].startswith(
        "This session token has expired. Ask the owner of this Stack for a fresh grant."
    )
    assert "Once they approve, collect the token within 15 minutes of their decision" in (
        texts["arrival.instructions"]
    )
    assert "The owner of this Stack must reach their ntfy app directly." in texts["approval.note"]
    assert "the tap on the owner's phone IS the human decision" == texts["approval.receipt_note"]
    assert "The owner's protected records are reserved to them and are never returned" in (
        texts["si.protected"]
    )


def _si_protected_text() -> str:
    return si.protected_call_refusal(
        "inspect_claim", {"claim_id": "a" * 64}, si.ProtectedIndex(frozenset({"a" * 64}), frozenset())
    )[1]


def test_the_2_0_1_protected_refusals_read_in_their_new_words(monkeypatch):
    """Patch 2.0.1 (the owner's ruling of 2026-12-02): the protected-id refusal
    speaks of the owner's protected records, with the owner's words from the
    settings, and carries none of the removed words, for a made-up owner, for
    none, and for the HIS settings this file already uses. What is refused,
    and when, is held by
    test_seat_protected.py::test_patch201_the_protected_refusals_refuse_exactly_as_before."""
    _set_owner(monkeypatch, MADE_UP)
    assert _si_protected_text() == PROTECTED_201["made_up"]
    _set_owner(monkeypatch, {})
    assert _si_protected_text() == PROTECTED_201["none"]
    for env in (MADE_UP, {}, HIS):
        _set_owner(monkeypatch, env)
        text = _si_protected_text().lower()
        for word in gone_words():
            assert word not in text, (sorted(env), word)
        assert "protected records are reserved to" in text, sorted(env)


def _reader_with_no_owner():
    """The one reader's own neutral words, taken from the reader itself: an
    Owner with nothing set, and read_owner() with no owner set (the suite's
    empty root), which must agree."""
    from sovereign_stack.owner import Owner, read_owner

    neutral = Owner()
    read = read_owner()
    assert (read.name, read.house, read.pronouns) == (None, None, None)
    for method in ("who", "whose", "who_of_house", "house_short"):
        assert getattr(read, method)() == getattr(neutral, method)()
    return neutral


def test_the_guarded_reader_falls_back_to_the_neutral_words(monkeypatch):
    """REVIEW FIX (O4): owner_text's fallback is held equal to the one
    reader's neutral words, attribute by attribute, for EVERY attribute the
    fallback defines (enumerated from the class, so one added later is
    covered too). The reader's side comes from the reader, never a copy."""
    import owner_text
    from sovereign_stack.owner import cap

    monkeypatch.setattr(owner_text, "_owner_reader", None)
    fallback = owner_text.read_owner()
    assert isinstance(fallback, owner_text._Neutral)
    neutral = _reader_with_no_owner()
    names = [n for n in vars(owner_text._Neutral) if not n.startswith("_")]
    assert set(names) >= {
        "name", "house", "pronouns", "subject", "object", "possessive", "reflexive",
        "who", "whose", "who_of_house", "house_short", "verb",
    }
    for name in names:
        mine, theirs = getattr(fallback, name), getattr(neutral, name)
        if name == "verb":
            for pair in (("approves", "approve"), ("is", "are")):
                assert mine(*pair) == theirs(*pair), name
        elif callable(mine):
            assert mine() == theirs(), name
        else:
            assert mine == theirs, name
    for text in ("the owner of this Stack", "the owner's", ""):
        assert owner_text.cap(text) == cap(text)


def test_the_watchmans_fallback_is_the_readers_neutral_words(monkeypatch):
    """REVIEW FIX (O4): spool_writer._owner_words() falls back to its own
    words when the Stack's package cannot be imported. Forced here (the module
    entry set to None makes the import raise) and held equal, word by word, to
    the one reader's neutral words for every attribute it uses."""
    neutral = _reader_with_no_owner()
    expected = (neutral.who(), neutral.possessive, neutral.object)
    assert sw._owner_words() == expected  # the reader's path, no owner set
    monkeypatch.setitem(sys.modules, "sovereign_stack.owner", None)
    with pytest.raises(ImportError):
        from sovereign_stack.owner import read_owner  # noqa: F401
    assert sw._owner_words() == expected  # the fallback's path


# ── item 8: NO TEST READS THE REAL OWNER SETTINGS (this suite) ──────────────


def test_a_settings_file_where_the_real_default_would_resolve_is_not_read(monkeypatch, tmp_path):
    """Plant a made-up owner.json at <HOME>/.sovereign, point HOME there for
    this test only and unset SOVEREIGN_ROOT: that is where the reader's default
    would resolve. The suite's reader, and the bridge's guarded one, must not
    see it."""
    import owner_text

    from sovereign_stack import owner

    home = tmp_path / "home"
    (home / ".sovereign").mkdir(parents=True)
    (home / ".sovereign" / "owner.json").write_text(
        json.dumps({"name": "Planted Person", "house": "the Planted House"})
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SOVEREIGN_ROOT", raising=False)
    assert Path(os.path.expanduser("~/.sovereign/owner.json")).exists()
    assert owner.read_owner().source == "none"
    assert owner_text.read_owner().name is None
    assert "Planted" not in _token_detail(monkeypatch, "expired")
    monkeypatch.setenv("SOVEREIGN_ROOT", str(home / ".sovereign"))
    assert owner.read_owner().name == "Planted Person"  # a test's own root is honoured


def test_no_owner_words_reach_the_texts_built_at_import():
    """Built once at import (conftest isolates the reader before `bridge` or
    `seat_identity` is imported): none names anyone, whatever settings file
    this machine holds."""
    assert "Anthony" not in si._DENY_DETAIL["governance"]
    assert "being them." in si._DENY_DETAIL["governance"]
