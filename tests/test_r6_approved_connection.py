"""R6: the full door's tap is dropped for connections the owner already approved.

The owner's ruling R6 (2026-12-01): the
approval tap on the full door (where_did_i_leave_off) is dropped for seats he
has ALREADY approved, on both connectors.

What "already approved" is in code (built 2026-12-02): on the Claude connector,
the calling token family carries the owner's own tap from its authorize
(oauth.OWNER_TAP_FIELD), written only on the bridge-confirmed {approved: true}
branch and carried through the code exchange and every refresh rotation; the
family must be live (load_valid_access). On the ChatGPT connector the full door
has no approval step at all, so nothing is dropped and nothing is added.

Each test below is a statement of who can and cannot read, before and after.
Hermetic: every storage path is in tmp_path, the bridge's approval calls and
the native handlers are stubbed, no network. All seats and grants are made up.
"""

import asyncio
import base64
import hashlib
import json
import secrets
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from mcp.types import TextContent

_CLIENTS = Path(__file__).parent.parent / "clients"
if str(_CLIENTS) not in sys.path:
    sys.path.insert(0, str(_CLIENTS))

from bridge_core import rings  # noqa: E402
from claude_bridge import elevation, mcp_native, oauth, tiers  # noqa: E402
from claude_bridge.elevation import ElevationStatus  # noqa: E402

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CLIENT = "made-up-connector-client"
FULL_DOOR = "where_did_i_leave_off"


# ── Hermetic storage and a tap-approving bridge stub ─────────────────────────


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("codes", "tokens", "refresh", "approvals", "elevations", "audit"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(oauth, "_CODES_DIR", tmp_path / "codes")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tmp_path / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", tmp_path / "refresh")
    monkeypatch.setattr(oauth, "_APPROVALS_DIR", tmp_path / "approvals")
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")
    monkeypatch.setattr(oauth, "_BRIDGE_TOKEN", "made-up-bridge-token")
    monkeypatch.setattr(elevation, "_ELEV_DIR", tmp_path / "elevations")
    monkeypatch.setattr(elevation, "_AUDIT_DIR", tmp_path / "audit")
    audit_log = tmp_path / "audit" / "destructive_calls.jsonl"
    monkeypatch.setattr(elevation, "_AUDIT_LOG", audit_log)

    async def _request(*, summary, client_id, redirect_uri, audience, code, requester_ip=""):
        return {
            "approval_id": "aid-" + secrets.token_urlsafe(12),
            "code": code,
            "notification_sent": True,
        }

    async def _confirm(aid):
        return {"approved": True}

    async def _status(aid):
        return {"status": "approved"}

    monkeypatch.setattr(oauth, "_bridge_approval_request", _request)
    monkeypatch.setattr(oauth, "_bridge_approval_confirm", _confirm)
    monkeypatch.setattr(oauth, "_bridge_approval_status", _status)
    oauth._save_clients(
        {
            CLIENT: {
                "client_id": CLIENT,
                "redirect_uris": [CALLBACK],
                "grant_types": ["authorization_code", "refresh_token"],
                "registered_by": "dcr",
                "client_id_issued_at": 1,
            }
        }
    )
    return audit_log


def _asgi(handler, method="GET", path="/claude/oauth/authorize", query="", body=b"", headers=None):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": headers or [],
        "client": ("127.0.0.1", 5555),
    }
    sent = []
    chunks = [body]

    async def receive():
        return {
            "type": "http.request",
            "body": chunks.pop(0) if chunks else b"",
            "more_body": False,
        }

    async def send(message):
        sent.append(message)

    asyncio.run(handler(scope, receive, send))
    return sent


def _status_of(sent):
    return next(m for m in sent if m["type"] == "http.response.start")["status"]


def _body_of(sent):
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _tapped_grant():
    """The real flow: GET authorize (bridge asks the owner), POST authorize
    (bridge confirms his tap), code exchange. Returns the token response."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    params = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "s",
    }
    page = _body_of(_asgi(oauth.handle_authorize, query=urllib.parse.urlencode(params)))
    aid = page.split(b'name="approval_id" value="')[1].split(b'"')[0].decode()
    form = {
        "action": "approve",
        "approval_id": aid,
        "client_id": CLIENT,
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "s",
        "scope": "",
    }
    sent = _asgi(oauth.handle_authorize, method="POST", body=urllib.parse.urlencode(form).encode())
    loc = dict(next(m for m in sent if m["type"] == "http.response.start")["headers"])
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(loc[b"location"].decode()).query)["code"][0]
    tok = _asgi(
        oauth.handle_token,
        method="POST",
        path="/claude/oauth/token",
        body=urllib.parse.urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": CALLBACK,
                "client_id": CLIENT,
            }
        ).encode(),
    )
    assert _status_of(tok) == 200, _body_of(tok)
    return json.loads(_body_of(tok))


def _untapped_access():
    """A live family as every family on disk is before this build: no stamp."""
    return oauth._mint_token_pair(
        CLIENT, "native", oauth.CANONICAL_RESOURCE, "fam-made-up-untapped"
    )["access_token"]


# ── Calling a tool through the real gate, with the native handlers stubbed ──


@pytest.fixture
def native(monkeypatch):
    from sovereign_stack.server import list_tools as real_list_tools

    calls, asks = [], []

    async def fake_handle_tool(name, arguments):
        calls.append(name)
        return [TextContent(type="text", text="native-ok")]

    summaries = []

    async def fake_ensure(tool, family_id, client_id, req_hash, summary=""):
        # The Door is stubbed: pending until the test says his tap was
        # confirmed for this call (out["tap"]), then active, as ensure_elevation
        # reports after a confirmed poll.
        asks.append(tool)
        summaries.append(summary)
        if out.get("tap"):
            # The active record a confirmed poll leaves, with the summary his
            # tap showed (the gate reads it back when it consumes the record).
            elevation._save_elevation(
                tool, family_id, req_hash, {"status": "active", "summary": summary}
            )
            return ElevationStatus("active", "Elevation active.", code="made-up-code")
        return ElevationStatus("pending", "Pairing code: 'made-up-code'.", code="made-up-code")

    monkeypatch.setattr(mcp_native, "_native", lambda: (real_list_tools, fake_handle_tool))
    monkeypatch.setattr(mcp_native, "_registry_names", None)
    monkeypatch.setattr(mcp_native.elevation, "ensure_elevation", fake_ensure)

    out = {}

    async def stub_handle_request(scope, receive, send):
        # What the session manager does for a tools/call: run the server's
        # handler inside this request, with the grant the gate bound.
        result = await mcp_native.claude_call_tool(out["tool"], dict(out["args"]))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": result[0].text.encode()})

    monkeypatch.setattr(mcp_native.session_manager, "handle_request", stub_handle_request)

    def call(token, tool, args=None, tap=False):
        out["tool"], out["args"], out["tap"] = tool, args or {}, tap
        sent = _asgi(
            mcp_native.handle_claude_mcp,
            method="POST",
            path="/claude/mcp",
            headers=[(b"authorization", f"Bearer {token}".encode())],
        )
        return _status_of(sent), _body_of(sent)

    call.calls, call.asks, call.summaries = calls, asks, summaries
    return call


# The step an unapproved connection meets on the base commit (12919c8), byte
# for byte: the gate's refusal for the full door with the stubbed Door detail.
BASE_FULL_DOOR_STEP = json.dumps(
    {
        "error": "step_up_required",
        "tool": FULL_DOOR,
        "state": "pending",
        "pairing_code": "made-up-code",
        "detail": tiers.STEP_UP_REASONS[FULL_DOOR] + " Pairing code: 'made-up-code'.",
    },
    indent=2,
).encode()
BASE_SET_POLICY_STEP = json.dumps(
    {
        "error": "step_up_required",
        "tool": "set_policy",
        "state": "pending",
        "pairing_code": "made-up-code",
        "detail": "Pairing code: 'made-up-code'.",
    },
    indent=2,
).encode()


def _audit_events(audit_log):
    return [e["event"] for e in _audit_lines(audit_log)]


def _audit_lines(audit_log):
    if not audit_log.exists():
        return []
    return [json.loads(line) for line in audit_log.read_text().splitlines()]


SEAT_A = "made-up-seat-alpha"
SEAT_B = "made-up-seat-beta"


def _as(seat):
    return {} if seat is None else {"source_instance": seat}


# ── The record ───────────────────────────────────────────────────────────────


class TestTheTapIsRecordedOnTheFamily:
    def test_tapped_authorize_stamps_the_family(self, env):
        grant = _tapped_grant()
        rec = oauth.load_valid_access(grant["access_token"])
        assert oauth.family_owner_tapped(rec) is True

    def test_refresh_rotation_carries_the_stamp(self, env):
        grant = _tapped_grant()
        sent = _asgi(
            oauth.handle_token,
            method="POST",
            path="/claude/oauth/token",
            body=urllib.parse.urlencode(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": grant["refresh_token"],
                    "client_id": CLIENT,
                }
            ).encode(),
        )
        assert _status_of(sent) == 200
        rotated = json.loads(_body_of(sent))
        assert oauth.family_owner_tapped(oauth.load_valid_access(rotated["access_token"]))

    def test_a_family_without_the_stamp_is_not_approved(self, env):
        assert oauth.family_owner_tapped(oauth.load_valid_access(_untapped_access())) is False

    def test_a_malformed_stamp_is_not_approved(self, env):
        assert oauth.family_owner_tapped({oauth.OWNER_TAP_FIELD: "yes"}) is False
        assert oauth.family_owner_tapped({oauth.OWNER_TAP_FIELD: ""}) is False
        assert oauth.family_owner_tapped(None) is False


# ── Who can read the full door ───────────────────────────────────────────────


class TestWhoReadsTheFullDoor:
    """Per seat name on an approved connection (HQ's ruling, 2026-12-02)."""

    def _approve(self, native, token, seat):
        """The first call under `seat` meets the step; his tap confirmed for
        that call lets it run and remembers the name."""
        assert native(token, FULL_DOOR, _as(seat)) == (200, BASE_FULL_DOOR_STEP)
        assert native(token, FULL_DOOR, _as(seat), tap=True) == (200, b"native-ok")

    def test_first_name_meets_the_step_then_is_not_asked_again(self, env, native):
        token = _tapped_grant()["access_token"]
        # First call under a name he has not approved here: the base step,
        # byte for byte, and his tap shows the name.
        assert native(token, FULL_DOOR, _as(SEAT_A)) == (200, BASE_FULL_DOOR_STEP)
        # Since the tap-name build (2026-12-02) the name is shown quoted.
        assert native.summaries[-1] == f'source_instance="{SEAT_A}"'
        assert native.calls == []
        # His tap confirmed: the call runs and the name is remembered.
        assert native(token, FULL_DOOR, _as(SEAT_A), tap=True) == (200, b"native-ok")
        assert "full_door_seat_remembered" in _audit_events(env)
        asks_before = len(native.asks)
        # Later calls under that exact name: no new tap.
        for _ in range(2):
            assert native(token, FULL_DOOR, _as(SEAT_A)) == (200, b"native-ok")
        assert len(native.asks) == asks_before  # the Door was never asked again
        assert native.calls == [FULL_DOOR] * 3

    def test_the_audit_line_carries_the_name(self, env, native):
        token = _tapped_grant()["access_token"]
        self._approve(native, token, SEAT_A)
        native(token, FULL_DOOR, _as(SEAT_A))
        passed = [e for e in _audit_lines(env) if e["event"] == "full_door_approved_seat"]
        assert len(passed) == 1 and passed[0]["seat"] == SEAT_A
        remembered = [e for e in _audit_lines(env) if e["event"] == "full_door_seat_remembered"]
        assert remembered[0]["seat"] == SEAT_A

    def test_a_second_name_on_the_same_connection_meets_the_step(self, env, native):
        token = _tapped_grant()["access_token"]
        self._approve(native, token, SEAT_A)
        assert native(token, FULL_DOOR, _as(SEAT_B)) == (200, BASE_FULL_DOOR_STEP)

    @pytest.mark.parametrize(
        "variant", [" " + SEAT_A, SEAT_A + " ", "\t" + SEAT_A, SEAT_A + "\n", SEAT_A.upper()]
    )
    def test_a_near_name_meets_the_step(self, env, native, variant):
        token = _tapped_grant()["access_token"]
        self._approve(native, token, SEAT_A)
        assert native(token, FULL_DOOR, _as(variant)) == (200, BASE_FULL_DOOR_STEP)

    def test_a_name_remembered_on_one_connection_meets_the_step_on_another(self, env, native):
        first = _tapped_grant()["access_token"]
        second = _tapped_grant()["access_token"]
        self._approve(native, first, SEAT_A)
        assert native(second, FULL_DOOR, _as(SEAT_A)) == (200, BASE_FULL_DOOR_STEP)

    @pytest.mark.parametrize("seat", [None, "", "unknown", "test", "Unknown", " unknown "])
    def test_a_placeholder_or_missing_name_meets_the_step_every_time(self, env, native, seat):
        token = _tapped_grant()["access_token"]
        for _ in range(2):
            assert native(token, FULL_DOOR, _as(seat)) == (200, BASE_FULL_DOOR_STEP)
            # Even after his tap for that call, nothing is remembered.
            assert native(token, FULL_DOOR, _as(seat), tap=True) == (200, b"native-ok")
        assert native(token, FULL_DOOR, _as(seat)) == (200, BASE_FULL_DOOR_STEP)
        assert "full_door_seat_remembered" not in _audit_events(env)

    def test_a_name_the_tap_did_not_show_whole_is_not_remembered(self, env, native):
        token = _tapped_grant()["access_token"]
        # Over the bound the tap shows whole (was: over 40 characters, before
        # the tap-name build of 2026-12-02).
        long_name = "made-up-seat-" + "x" * elevation.SEAT_NAME_SHOWN_WHOLE_MAX_CHARS
        self._approve(native, token, long_name)
        assert native(token, FULL_DOOR, _as(long_name)) == (200, BASE_FULL_DOOR_STEP)

    def test_never_approved_connection_meets_the_same_step_even_after_a_tap(self, env, native):
        token = _untapped_access()
        assert native(token, FULL_DOOR, _as(SEAT_A)) == (200, BASE_FULL_DOOR_STEP)
        assert native(token, FULL_DOOR, _as(SEAT_A), tap=True) == (200, b"native-ok")
        assert native(token, FULL_DOOR, _as(SEAT_A)) == (200, BASE_FULL_DOOR_STEP)
        assert native(token, FULL_DOOR) == (200, BASE_FULL_DOOR_STEP)

    def test_names_ride_the_refresh_like_the_mark(self, env, native):
        grant = _tapped_grant()
        self._approve(native, grant["access_token"], SEAT_A)
        sent = _asgi(
            oauth.handle_token,
            method="POST",
            path="/claude/oauth/token",
            body=urllib.parse.urlencode(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": grant["refresh_token"],
                    "client_id": CLIENT,
                }
            ).encode(),
        )
        rotated = json.loads(_body_of(sent))["access_token"]
        assert native(rotated, FULL_DOOR, _as(SEAT_A)) == (200, b"native-ok")
        assert native(rotated, FULL_DOOR, _as(SEAT_B)) == (200, BASE_FULL_DOOR_STEP)

    def test_revocation_brings_the_step_back_for_every_name(self, env, native):
        token = _tapped_grant()["access_token"]
        self._approve(native, token, SEAT_A)
        self._approve(native, token, SEAT_B)
        oauth.revoke_family(oauth.load_valid_access(token)["family_id"])
        for seat in (SEAT_A, SEAT_B):
            status, _ = native(token, FULL_DOOR, _as(seat))
            assert status == 401  # the connection is gone
        # Reconnected by a new tap: a new connection that remembers no name.
        fresh = _tapped_grant()["access_token"]
        for seat in (SEAT_A, SEAT_B):
            assert native(fresh, FULL_DOOR, _as(seat)) == (200, BASE_FULL_DOOR_STEP)

    def test_run_out_connection_meets_the_step_again(self, env, native):
        token = _tapped_grant()["access_token"]
        self._approve(native, token, SEAT_A)
        path = oauth._token_path("access", token)
        data = json.loads(path.read_text())
        data["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        path.write_text(json.dumps(data))
        status, _ = native(token, FULL_DOOR, _as(SEAT_A))
        assert status == 401


class TestNothingElseMoves:
    def test_approved_connection_still_steps_up_for_other_destructive_tools(self, env, native):
        status, body = native(_tapped_grant()["access_token"], "set_policy")
        assert (status, body) == (200, BASE_SET_POLICY_STEP)
        assert native.calls == []

    def test_unapproved_connection_other_destructive_tool_unchanged(self, env, native):
        assert native(_untapped_access(), "set_policy") == (200, BASE_SET_POLICY_STEP)

    def test_a_base_tier_write_passes_for_both_as_before(self, env, native):
        for token in (_tapped_grant()["access_token"], _untapped_access()):
            assert native(token, "record_insight") == (200, b"native-ok")
        assert native.asks == []

    def test_a_destructive_write_steps_up_for_both_as_before(self, env, native):
        for token in (_tapped_grant()["access_token"], _untapped_access()):
            status, body = native(token, "supersede_insight")
            assert json.loads(body)["error"] == "step_up_required"
        assert native.calls == []

    def test_the_full_door_keeps_its_tier(self):
        assert tiers.classify(FULL_DOOR) == tiers.TIER_STEP_UP
        waived = tiers.APPROVED_CONNECTION_TOOLS
        assert waived == frozenset({FULL_DOOR})


class TestChatGPTConnector:
    def test_full_door_has_no_approval_step_there_and_none_is_added(self):
        # Ring 1 on the ChatGPT connector: read freely, no step-up exists. R6
        # drops nothing here and adds nothing.
        assert FULL_DOOR in rings.CANONICAL_RING_1


# ── The tap shows the seat's whole name (tap-name build, 2026-12-02) ─────────
#
# A name is remembered only if his tap showed it whole. Before this build the
# summary cut a name past 40 characters and split items on ", ", so such names
# met the step on every call. Each name below is made up.

BOUND = elevation.SEAT_NAME_SHOWN_WHOLE_MAX_CHARS
_PLAIN = __import__("re").compile(r"[a-z_][a-z0-9_]*")
_BARE = __import__("re").compile(r"<[A-Za-z_]+>|[^,\s]+")


def _parse_summary(summary):
    """Read a full-door summary as the owner would, item by item: a key (plain
    or quoted) '=' a value (quoted, or a bare scalar / <type>), items joined
    by ', ', and a lone '…' for what was left out. Raises on anything else."""
    dec = json.JSONDecoder()
    items, i = [], 0
    while i < len(summary):
        if summary.startswith("…", i):
            items.append(("…", None))
            i += 1
        else:
            if summary[i] == '"':
                key, i = dec.raw_decode(summary, i)
            else:
                m = _PLAIN.match(summary, i)
                assert m, (summary, i)
                key, i = m.group(0), m.end()
            assert summary[i] == "=", (summary, i)
            i += 1
            if summary[i] == '"':
                val, i = dec.raw_decode(summary, i)
            else:
                m = _BARE.match(summary, i)
                assert m, (summary, i)
                val, i = m.group(0), m.end()
            items.append((key, val))
        if i < len(summary):
            assert summary.startswith(", ", i), (summary, i)
            i += 2
    return items


def _names_shown(summary):
    return [v for k, v in _parse_summary(summary) if k == "source_instance"]


def _remembered(token):
    return oauth.family_seats(oauth.load_valid_access(token))


WHOLE_NAMES = [
    "made-up-seat-" + "x" * 28,  # 41
    "made-up-seat-" + "y" * 67,  # 80
    "made-up-seat-" + "z" * (BOUND - 13),  # exactly the bound
    "made-up-seat, phone",  # a comma and a space
    "Made Up Seat - made-up-model-1 (made-up place)",  # parentheses, 46
    'made-up "quoted" seat',  # quotes
    "made-up-séat",  # a non-ASCII letter
    "made-up\\seat",  # a backslash
    "made-up-seat, source_instance=made-up-other",  # a name that quotes a name
]


class TestTheTapShowsTheWholeName:
    @pytest.mark.parametrize("seat", WHOLE_NAMES)
    def test_shown_whole_then_remembered_exactly(self, env, native, seat):
        assert len(WHOLE_NAMES[2]) == BOUND
        token = _tapped_grant()["access_token"]
        assert native(token, FULL_DOOR, _as(seat)) == (200, BASE_FULL_DOOR_STEP)
        # The owner's summary shows exactly one name, and it is this one.
        assert _names_shown(native.summaries[-1]) == [seat]
        assert native.summaries[-1] == elevation.seat_item(seat)
        assert native(token, FULL_DOOR, _as(seat), tap=True) == (200, b"native-ok")
        assert _remembered(token) == (seat,)
        asks = len(native.asks)
        assert native(token, FULL_DOOR, _as(seat)) == (200, b"native-ok")
        assert len(native.asks) == asks

    @pytest.mark.parametrize("extra", [1, 72])
    def test_over_the_bound_shown_cut_as_before_and_never_remembered(self, env, native, extra):
        seat = "made-up-seat-" + "q" * (BOUND - 13 + extra)
        token = _tapped_grant()["access_token"]
        args = {"source_instance": seat, "thread": "made-up-thread"}
        assert native(token, FULL_DOOR, args) == (200, BASE_FULL_DOOR_STEP)
        # Today's summary, byte for byte: the name cut at 40 characters.
        assert native.summaries[-1] == elevation.summarize_and_hash(FULL_DOOR, args)[0]
        assert f"source_instance={seat[:37]}…" in native.summaries[-1]
        assert native(token, FULL_DOOR, args, tap=True) == (200, b"native-ok")
        assert _remembered(token) == ()
        assert native(token, FULL_DOOR, args) == (200, BASE_FULL_DOOR_STEP)
        said = [e for e in _audit_lines(env) if e["event"] == "full_door_seat_not_remembered"]
        assert said and said[0]["seat_length"] == len(seat) and said[0]["bound"] == BOUND
        assert "seat" not in said[0]

    @pytest.mark.parametrize(
        "variant",
        [
            SEAT_A + "\n",
            SEAT_A + "\r\n",
            SEAT_A + "​",  # zero-width space
            SEAT_A + " ",  # line separator
            "made-up-seаt-alpha",  # Cyrillic a
            "made-up-seat alpha",  # no-break space
            " " + SEAT_A,
            SEAT_A + " ",
            "made-up-seat-alpha\x7f",  # DEL
            "made-up-seat-alpha\x1b[2K",  # an escape sequence
        ],
    )
    def test_a_name_with_a_break_or_invisible_mark_cannot_look_like_another(
        self, env, native, variant
    ):
        token = _tapped_grant()["access_token"]
        self_item = elevation.seat_item(SEAT_A)
        # Remember SEAT_A first.
        native(token, FULL_DOOR, _as(SEAT_A))
        native(token, FULL_DOOR, _as(SEAT_A), tap=True)
        assert native(token, FULL_DOOR, _as(variant)) == (200, BASE_FULL_DOOR_STEP)
        shown = native.summaries[-1]
        assert shown != self_item and _names_shown(shown) == [variant]
        # What he sees is printable ASCII only: no break, no invisible mark.
        assert all(0x20 <= ord(c) < 0x7F for c in shown), shown
        # Tapped, it is remembered as itself, never as SEAT_A.
        native(token, FULL_DOOR, _as(variant), tap=True)
        assert set(_remembered(token)) == {SEAT_A, variant}

    def test_a_name_shaped_like_two_arguments_reads_as_one(self, env, native):
        # The reviewer's case (2026-12-02): a quote, a comma and text shaped
        # like another argument. A quote inside is shown as ", so the only
        # double quotes on the line are the two around the name.
        seat = SEAT_A + '", thread="x'
        token = _tapped_grant()["access_token"]
        native(token, FULL_DOOR, _as(seat))
        shown = native.summaries[-1]
        assert shown == 'source_instance="' + SEAT_A + '\\u0022, thread=\\u0022x"'
        assert shown.count('"') == 2 and '\\"' not in shown
        assert _parse_summary(shown) == [("source_instance", seat)]
        native(token, FULL_DOOR, _as(seat), tap=True)
        assert _remembered(token) == (seat,)

    def test_runs_of_spaces_are_told_apart_on_an_html_page(self):
        assert elevation.shown_text("a  b") != elevation.shown_text("a b")
        assert "  " not in elevation.shown_text("a  b")
        for s in ("a  b", " a", "a ", "a b", "а", "\U0001f600", "\x7f", '"\\'):
            assert json.loads(elevation.shown_text(s)) == s

    @pytest.mark.parametrize(
        "decoy",
        [
            {"thread": 'x", source_instance="made-up-victim'},
            {"thread": "x, source_instance=made-up-victim"},
            {"source_instance​": "made-up-victim"},
            {"Source_instance": "made-up-victim"},
            {'a", source_instance="made-up-victim': "x"},
        ],
    )
    def test_no_other_argument_can_read_as_the_name(self, env, native, decoy):
        token = _tapped_grant()["access_token"]
        args = {"source_instance": SEAT_A, **decoy}
        native(token, FULL_DOOR, args)
        shown = native.summaries[-1]
        assert shown.startswith(elevation.seat_item(SEAT_A) + ", ")
        assert _names_shown(shown) == [SEAT_A]
        native(token, FULL_DOOR, args, tap=True)
        assert _remembered(token) == (SEAT_A,)

    def test_the_name_is_first_past_the_sixth_argument_and_the_200_cap(self, env, native):
        token = _tapped_grant()["access_token"]
        seat = "made-up-seat-" + "w" * (BOUND - 13)
        args = {"source_instance": seat}
        args.update({f"a{i}": "v" * 60 for i in range(8)})  # keys sorting before it
        native(token, FULL_DOOR, args)
        shown = native.summaries[-1]
        assert shown.startswith(elevation.seat_item(seat) + ", ")
        rest = shown[len(elevation.seat_item(seat)) + 2 :]
        assert len(rest) <= 200 and rest.endswith("…")
        assert _names_shown(shown) == [seat]
        native(token, FULL_DOOR, args, tap=True)
        assert _remembered(token) == (seat,)

    def test_the_argument_hash_is_unchanged(self):
        for args in ({"source_instance": SEAT_A}, {"source_instance": "x" * 200, "thread": "t"}):
            assert (
                elevation.summarize_seat_call(FULL_DOOR, args)[1]
                == elevation.summarize_and_hash(FULL_DOOR, args)[1]
            )

    @pytest.mark.parametrize("seat", [None, "", "unknown", " unknown ", "test", 5])
    def test_missing_or_placeholder_names_are_summarized_as_before(self, env, native, seat):
        token = _tapped_grant()["access_token"]
        args = {} if seat is None else {"source_instance": seat, "thread": "made-up-thread"}
        assert native(token, FULL_DOOR, args) == (200, BASE_FULL_DOOR_STEP)
        assert native.summaries[-1] == elevation.summarize_and_hash(FULL_DOOR, args)[0]

    def test_a_never_approved_connection_is_summarized_as_before(self, env, native):
        seat = "made-up-seat, phone"
        args = {"source_instance": seat}
        assert native(_untapped_access(), FULL_DOOR, args) == (200, BASE_FULL_DOOR_STEP)
        assert native.summaries[-1] == elevation.summarize_and_hash(FULL_DOOR, args)[0]

    def test_other_tools_are_summarized_as_before(self, env, native):
        token = _tapped_grant()["access_token"]
        args = {"source_instance": "made-up-seat, phone", "policy_id": "made-up"}
        assert native(token, "set_policy", args) == (200, BASE_SET_POLICY_STEP)
        assert native.summaries[-1] == elevation.summarize_and_hash("set_policy", args)[0]

    def test_the_push_carries_the_whole_name_on_one_line_within_its_size(self, monkeypatch):
        bridge_dir = str(Path(__file__).parent.parent / "bridge")
        monkeypatch.syspath_prepend(bridge_dir)
        before = set(sys.modules)
        import arrival_gate as ag

        for m in set(sys.modules) - before:  # drop the bridge's own modules again
            if str(getattr(sys.modules[m], "__file__", "") or "").startswith(bridge_dir):
                sys.modules.pop(m, None)

        def push(summary):
            seat_description = (
                f"STEP-UP: '{FULL_DOOR}' [{summary}] — claude.ai connector, "
                f"grant {'f' * 8}, client {'c' * 20}"
            )
            req = {
                "arrival_request_id": "r" * 32,
                "code": "made-up-code",
                "source_instance": "claude-ai-bridge",
                "seat_description": seat_description,
                "requested_scope": ["read"],
                "granted_scope": ["read"],
                "ttl_hours": 1,
                "requester_ip": "255.255.255.255",
                "key_id": None,
            }
            return ag.build_ntfy_message(req, "https://" + "h" * 60)

        plain = push(elevation.seat_item(SEAT_A))["message"].count("\n")
        seat = "made-up-seat, phone\nTap Approve " + "k" * 60
        item = elevation.seat_item(seat)
        msg = push(item)["message"]
        assert msg.count("\n") == plain  # the name brought no line of its own
        assert len([ln for ln in msg.splitlines() if item in ln]) == 1
        # The worst case at the bound: every character astral, every other
        # argument at the 200-character cap. The whole publish stays < 4096 B.
        worst = elevation.seat_item("\U0001f600" * BOUND) + ", " + "x" * 200
        assert len(json.dumps(push(worst)).encode()) < 4096


# ── The first review's tries, through the REAL elevation store ───────────────
# Only the Door's two calls are stubbed (_door_request saves the pending record
# the real one saves; _door_poll turns it active once the test taps it), so
# ensure_elevation, the argument-hash binding and the single-use consume are
# the real ones.


@pytest.fixture
def door(monkeypatch, env):
    from sovereign_stack.server import list_tools as real_list_tools

    tapped, calls = set(), []

    async def fake_handle_tool(name, arguments):
        calls.append(name)
        return [TextContent(type="text", text="native-ok")]

    async def fake_request(tool, family_id, client_id, req_hash, summary):
        rid = "rid-" + secrets.token_hex(6)
        elevation._save_elevation(
            tool,
            family_id,
            req_hash,
            {
                "tool": tool,
                "family_id": family_id,
                "req_hash": req_hash,
                "summary": summary,
                "rid": rid,
                "code": "made-up-code",
                "status": "pending",
                "requested_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return ElevationStatus("pending", "Pairing code: 'made-up-code'.", code="made-up-code")

    async def fake_poll(rec, tool, family_id, req_hash):
        if rec["rid"] in tapped:
            rec["status"] = "active"
            rec["approved_at"] = datetime.now(timezone.utc).isoformat()
            elevation._save_elevation(tool, family_id, req_hash, rec)
            return ElevationStatus("active", "approved", code="made-up-code")
        return ElevationStatus("pending", "Pairing code: 'made-up-code'.", code="made-up-code")

    monkeypatch.setattr(elevation, "_door_request", fake_request)
    monkeypatch.setattr(elevation, "_door_poll", fake_poll)
    monkeypatch.setattr(mcp_native, "_native", lambda: (real_list_tools, fake_handle_tool))
    monkeypatch.setattr(mcp_native, "_registry_names", None)
    holder = {}

    async def stub_handle_request(scope, receive, send):
        result = await mcp_native.claude_call_tool(holder["tool"], dict(holder["args"]))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": result[0].text.encode()})

    monkeypatch.setattr(mcp_native.session_manager, "handle_request", stub_handle_request)

    def call(token, args):
        holder["tool"], holder["args"] = FULL_DOOR, args
        sent = _asgi(
            mcp_native.handle_claude_mcp,
            method="POST",
            path="/claude/mcp",
            headers=[(b"authorization", f"Bearer {token}".encode())],
        )
        body = _body_of(sent)
        return "RAN" if body == b"native-ok" else json.loads(body)["error"]

    def tap_all_pending():
        for p in elevation._ELEV_DIR.glob("*.json"):
            rec = json.loads(p.read_text())
            if rec.get("status") == "pending":
                tapped.add(rec["rid"])

    call.tap_all_pending, call.calls = tap_all_pending, calls
    return call


class TestTheReviewTriesStillFail:
    def _approve(self, door, token, args):
        assert door(token, args) == "step_up_required"
        door.tap_all_pending()
        assert door(token, args) == "RAN"

    def test_a_tap_for_one_name_does_not_run_or_remember_another(self, door):
        token = _tapped_grant()["access_token"]
        gamma, delta = _as("made-up-seat-gamma"), _as("made-up-seat-delta")
        assert door(token, gamma) == "step_up_required"
        door.tap_all_pending()  # his tap is for gamma's exact arguments
        assert door(token, delta) == "step_up_required"
        assert "made-up-seat-delta" not in _remembered(token)
        assert door(token, gamma) == "RAN"
        assert _remembered(token) == ("made-up-seat-gamma",)

    def test_a_name_that_quotes_a_remembered_name_meets_the_step(self, door):
        token = _tapped_grant()["access_token"]
        self._approve(door, token, _as(SEAT_A))
        for near in (f"{SEAT_A}, source_instance={SEAT_A}", f"{SEAT_A}, made-up-tail"):
            assert door(token, _as(near)) == "step_up_required"

    def test_a_cut_prefix_cannot_match_a_remembered_name(self, door):
        token = _tapped_grant()["access_token"]
        stem = "made-up-seat-" + "p" * 24  # 37 characters
        self._approve(door, token, _as(stem + "…"))
        assert _remembered(token) == (stem + "…",)
        assert door(token, _as(stem + "pppp")) == "step_up_required"

    def test_an_injected_name_while_the_real_one_is_cut_remembers_nothing(self, door):
        token = _tapped_grant()["access_token"]
        args = {
            "source_instance": "made-up-seat-" + "q" * BOUND,
            "thread": "x, source_instance=made-up-victim",
        }
        self._approve(door, token, args)
        assert _remembered(token) == ()
        assert door(token, _as("made-up-victim")) == "step_up_required"

    def test_a_request_made_under_the_old_summary_remembers_nothing(self, door, env):
        # A pending request left from before this build showed the name cut.
        token = _tapped_grant()["access_token"]
        family = oauth.load_valid_access(token)["family_id"]
        args = _as("made-up-seat-" + "r" * 47)  # 60 characters
        old_summary, req_hash = elevation.summarize_and_hash(FULL_DOOR, args)
        elevation._save_elevation(
            FULL_DOOR,
            family,
            req_hash,
            {
                "summary": old_summary,
                "rid": "rid-made-up-old",
                "code": "made-up-code",
                "status": "pending",
                "requested_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        door.tap_all_pending()
        assert door(token, args) == "RAN"
        assert _remembered(token) == ()
        said = [e for e in _audit_lines(env) if e["event"] == "full_door_seat_not_remembered"]
        assert said and said[-1]["reason"] == "the confirmed tap showed a different summary"
        assert door(token, args) == "step_up_required"

    def test_one_tap_runs_once_for_a_name_not_remembered(self, door):
        token = _tapped_grant()["access_token"]
        args = _as("made-up-seat-" + "s" * BOUND)
        self._approve(door, token, args)
        assert door(token, args) == "step_up_required"

    def test_a_forged_name_list_in_the_refresh_form_is_not_carried(self, door):
        grant = _tapped_grant()
        self._approve(door, grant["access_token"], _as(SEAT_A))
        sent = _asgi(
            oauth.handle_token,
            method="POST",
            path="/claude/oauth/token",
            body=urllib.parse.urlencode(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": grant["refresh_token"],
                    "client_id": CLIENT,
                    oauth.OWNER_SEATS_FIELD: "made-up-victim",
                }
            ).encode(),
        )
        rotated = json.loads(_body_of(sent))["access_token"]
        assert _remembered(rotated) == (SEAT_A,)
        assert door(rotated, _as("made-up-victim")) == "step_up_required"
