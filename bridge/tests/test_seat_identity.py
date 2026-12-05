"""Seat identity — the third auth path on POST /api/call.

The owner's ruling of 2026-09-05: a seat he started on the Stack's own machine
needs no token, each seated terminal holds its seat id as an environment
variable, and the bridge stamps that id on every write the seat makes.

EVERY TEST HERE IS A FAIL-CLOSED PROOF. The dangerous direction for this feature
is not "a seat is wrongly refused" — it is "something that is not a seat gets
the read+write surface." So the deny cases are the point, and each one is
written so that it FAILS if the corresponding guard is removed.

⚠ REWRITTEN 2026-09-06 AFTER THE CODEX REVIEW. The tests below used to prove a
LOOPBACK check. Loopback was never an identity — see the module docstring — so
every "the path works" test here now runs over the SEAT SOCKET, simulated by
stamping the same ASGI scope extension seat_socket stamps. The transport that
produces that extension (kernel peer credentials, the environment read, the
real socket) is proven separately and for real, subprocess and all, in
tests/test_seat_socket.py. Neither file is sufficient alone: this one would
pass against a listener that stamped anything it liked, and that one would pass
against a bridge that ignored the stamp.

FOUR HARNESS TRAPS, each of which would silently turn a real check into a
no-op:

  1. TestClient's default peer address is the STRING "testclient", not an IP.
     A loopback check written against it would pass in tests and gate nothing in
     production. Kept as history: the loopback check is GONE, and `tcp_client`
     below exists to prove that a TCP request is refused no matter what address
     or headers it presents.

  2. The registry path must be resolved fresh per request or SOVEREIGN_ROOT
     redirection is a no-op (bridge is imported at collection time, so a
     module-level constant is already bound). `registry` below sets the env var
     and NEVER touches the live ~/.sovereign — this suite writes to tmp_path
     only.

  3. tests/test_bridge_writepath.py monkeypatches bridge.check_auth to bypass
     auth. The new wrapper still routes the bearer branch THROUGH check_auth, so
     that bypass keeps working; test_writepath_auth_bypass_still_works below
     pins that, because breaking it would break a passing suite silently.

  4. TestClient runs the app's lifespan ONLY as a context manager. None of these
     tests use `with`, so no listener is started and no socket is ever bound —
     including under SOVEREIGN_ROOT. If you convert a test here to `with
     TestClient(...)`, check where it binds before you do.
"""

import io
import json
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
import seat_identity as si  # noqa: E402
# The pinned surface lives in suite_support so every suite decides against the
# same one; see its module docstring for why it is not resolved live.
from suite_support import (  # noqa: E402
    PINNED_PUBLISHED,
    PINNED_RETIRED,
    PUBLISHED_SINCE_PIN,
    release_stack_surface,
    stack_release_tree,
)
import seat_socket as ss  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SEAT = "grok-build-studio"

# The peer address a seated Studio terminal actually presents. It no longer
# grants anything — kept so the TCP-denial tests present a realistic request.
LOOPBACK_PEER = ("127.0.0.1", 51234)
# Something on the LAN. Not a seat, however friendly.
REMOTE_PEER = ("10.0.0.5", 51234)

READ_TOOL = "recall_insights"
WRITE_TOOL = "record_insight"


def peer(seat=SEAT, **overrides):
    """A VERIFIED peer identity, shaped exactly as seat_socket.resolve_peer
    returns it. `seat` is what the calling process's SOVEREIGN_SEAT says — not
    what the request declares in its header. Those two being separable is the
    entire point of the fix."""
    return {"ok": True, "pid": os.getpid(), "uid": os.getuid(), "seat": seat, **overrides}


class StampPeer:
    """The listener, simulated: stamps a peer identity into the ASGI scope.

    This is the ONE thing seat_socket does that a TestClient cannot, and it is
    faithful to the real thing in the way that matters — it sets the extension
    on the scope, which no header or body can do.
    """

    def __init__(self, app, verified):
        self.app = app
        self.verified = verified

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and self.verified is not None:
            extensions = dict(scope.get("extensions") or {})
            extensions[ss.SEAT_PEER_EXT] = self.verified
            scope = {**scope, "extensions": extensions}
        await self.app(scope, receive, send)


@pytest.fixture
def registry(monkeypatch, tmp_path):
    """A seat registry under a tmp SOVEREIGN_ROOT. Returns a writer so a test
    can change or delete it. NOTHING here touches ~/.sovereign."""
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    path = tmp_path / "hq" / "seats" / "registry.json"
    path.parent.mkdir(parents=True)

    def write(seats):
        path.write_text(json.dumps({"seats": seats}))

    write(
        {
            "hq-claude-studio": {"substrate": "anthropic", "kind": "hq", "enabled": True},
            SEAT: {"substrate": "xai", "kind": "seated", "enabled": True},
            "retired-seat": {"substrate": "xai", "kind": "seated", "enabled": False},
        }
    )
    write.path = path
    return write


@pytest.fixture
def calls(monkeypatch):
    """Record every (tool, arguments, seat) that reaches the stack.

    `.seats` is a parallel list rather than a third tuple element so the dozens
    of existing assertions on `calls[0][1]` keep meaning what they say.
    """

    class _Seen(list):
        pass

    seen = _Seen()
    seen.seats = []

    async def fake(tool, args, seat=None):
        seen.append((tool, args))
        seen.seats.append(seat)
        return {"ok": True, "result": {"echo": tool}}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake)
    return seen


def _run(coro):
    """Drive one coroutine to completion. Used by the transport-level tests,
    which call `call_mcp_tool` directly rather than through the app."""
    import asyncio

    return asyncio.run(coro)


@pytest.fixture
def stack_channel(monkeypatch):
    """The stack's ADVERTISEMENT of the caller-identity channel, stubbed.

    ⚠ STUBBED, NEVER THE LIVE HEARTBEAT. The guard's whole job is to believe
    the far end of the SSE hop, so a test that read the real one would be
    measuring whichever stack happens to be deployed on this machine at the
    moment the suite runs — green on Anthony's box, red on a clean checkout,
    and silently green again the day somebody deploys. Stubbing it is what
    makes the guard's own logic the thing under test.

    Set `box["payload"]` to a dict to change what the stack says, or to an
    exception instance to make the heartbeat refuse to answer at all.
    """
    box = {"payload": {"caller_identity_channel": si.CALLER_CHANNEL_NAME}}
    asked = []

    async def fake_heartbeat():
        asked.append(True)
        payload = box["payload"]
        if isinstance(payload, BaseException):
            raise payload
        return payload

    monkeypatch.setattr(bridge, "_stack_heartbeat_payload", fake_heartbeat)
    si.reset_caller_channel_cache()
    box["asked"] = asked
    yield box
    si.reset_caller_channel_cache()


@pytest.fixture
def sse_headers(monkeypatch):
    """Capture the headers of the real per-call SSE session.

    ⚠ THIS IS THE ONLY PLACE THE CHANNEL IS ACTUALLY PROVEN. Every other test
    in this file stubs `call_mcp_tool`, which is one layer ABOVE the transport
    — a stub would happily accept a seat the real code never put on the wire.
    Here the real `call_mcp_tool` runs and `sse_client` is what gets replaced,
    so what is asserted is the argument that leaves this process.

    The fake raises after recording; `call_mcp_tool` catches it and returns its
    own error envelope, which is all these tests need and avoids reimplementing
    an MCP session to learn one dict.
    """
    seen = []

    def fake_sse_client(url, headers=None, **kwargs):
        seen.append({"url": url, "headers": headers})
        raise RuntimeError("recorded, not connected")

    monkeypatch.setattr(bridge, "sse_client", fake_sse_client)
    return seen


def client(env_seat=SEAT, verified=None):
    """A client ON THE SEAT SOCKET: its connection carries a verified identity.

    `env_seat` is the seat the CALLING PROCESS is running as. Pass a different
    value than the header to reproduce the impersonation the review found.
    """
    return TestClient(
        StampPeer(bridge.app, peer(env_seat) if verified is None else verified),
        client=LOOPBACK_PEER,
    )


def tcp_client(addr=LOOPBACK_PEER):
    """A client on the ORDINARY TCP listener. No scope extension, ever — which
    is precisely what makes it not a seat."""
    return TestClient(bridge.app, client=addr)


def call(c, tool, headers, **args):
    return c.post("/api/call", json={"tool": tool, "arguments": args}, headers=headers)


def seat_hdr(seat=SEAT):
    return {"X-Sovereign-Seat": seat}


# `None` is a MEANINGFUL value for `verified` — it is what a TCP request has —
# so "not passed" needs its own sentinel. Defaulting on None would have made
# _reason(verified=None) silently test the happy path, which is how a helper
# quietly stops testing the thing its caller named.
_UNSET = object()


def _reason(tool=READ_TOOL, seat=SEAT, verified=_UNSET, extra=None):
    """The machine-readable denial reason, taken from resolve_seat directly.

    An HTTP 401 says only THAT the door was shut. Several guards shut it, and a
    test that asserts on prose can pass because two different messages happen to
    share a word — which is exactly how the registry-absence test passed with
    its guard deleted. This reads the reason the code itself named.

    `verified` defaults to a good peer seated as SEAT, so a test that changes
    only one variable is changing only one variable.
    """
    headers = dict(extra or {})
    try:
        si.resolve_seat(peer() if verified is _UNSET else verified, seat, headers)
    except si.SeatDenied as denied:
        return denied.reason
    return "allowed"


# ── The path works ──────────────────────────────────────────────────────────


def test_seated_terminal_may_read(registry, calls):
    r = call(client(), READ_TOOL, seat_hdr(), query="anything")
    assert r.status_code == 200, r.text
    assert calls[0][0] == READ_TOOL


def test_seated_terminal_may_write(registry, calls):
    r = call(client(), WRITE_TOOL, seat_hdr(), content="c", domain="d")
    assert r.status_code == 200, r.text
    assert calls[0][0] == WRITE_TOOL


def test_no_bearer_is_needed(registry, calls):
    """The whole point: a seated seat with no token can reach the record."""
    r = client().post(
        "/api/call", json={"tool": READ_TOOL, "arguments": {}}, headers=seat_hdr()
    )
    assert r.status_code == 200
    assert "authorization" not in {k.lower() for k in r.request.headers}


# ── The path fails closed ───────────────────────────────────────────────────


def test_a_seat_cannot_declare_another_seats_id(registry, calls):
    """⚠ THE P1 THE CODEX REVIEW FOUND, REPRODUCED AND THEN CLOSED.

    The finding: a process whose own environment named one registered seat
    could send a header naming a different registered seat, get a 200, and
    have the call dispatched under that other seat's name.

    Both seats below are registered and enabled, so nothing but the BINDING can
    refuse this. The old code validated registry membership and never asked
    which process was calling; seat ids are not secrets, so the header was a
    claim nobody checked. This is the test that fails if the env-match check at
    seat_identity.py is deleted — the socket is only the transport that makes
    the check possible, and a test that proves the socket proves nothing here.
    """
    r = call(client(env_seat="codex-astra-studio"), READ_TOOL, seat_hdr("hq-claude-studio"))
    assert r.status_code == 401, "a seat impersonated another seat"
    assert (
        _reason(seat="hq-claude-studio", verified=peer("codex-astra-studio"))
        == "seat_mismatch"
    )
    assert not calls, "a refused request must never reach the stack"


def test_a_seat_may_call_as_itself(registry, calls):
    """The other half of the binding, so the guard above cannot be satisfied by
    refusing everything. Same shape as the impersonation test, one variable
    changed: the header now names the process's own seat."""
    r = call(client(env_seat=SEAT), READ_TOOL, seat_hdr(SEAT))
    assert r.status_code == 200, r.text


def test_tcp_is_not_a_seat_path_at_all(registry, calls):
    """LOOPBACK WAS NEVER AN IDENTITY, and this is the test that says so.

    cloudflared runs on this machine and connects to 127.0.0.1:8100, so a
    request from the open internet arrives with a LOOPBACK peer. bridge.py
    already relies on this: its rate limiter treats CF-Connecting-IP as proof of
    tunnel origin, and the connector route notes request.client.host is ALWAYS
    127.0.0.1. So the address proves nothing, and neither does the absence of a
    forwarding header — any local process could send a bare, clean request.

    A TCP connection carries no scope extension because uvicorn never builds
    one, which is why this fails closed by construction rather than by a check.
    """
    for addr in (LOOPBACK_PEER, REMOTE_PEER):
        r = call(tcp_client(addr), READ_TOOL, seat_hdr())
        assert r.status_code == 401, f"{addr} took the seat path over TCP"
        assert "socket" in r.json()["detail"], "the 401 must say where to go instead"
    assert _reason(verified=None) == "not_socket"
    assert not calls


def test_forwarding_headers_are_refused_by_an_ALLOWLIST(registry, calls):
    """P2 FORWARDING, with the four headers the old denylist MISSED first.

    The review found X-Forwarded-Proto, X-Forwarded-Port, CF-Connecting-IPv6 and
    True-Client-IP each admitted a loopback request when supplied alone. The
    denylist could only ever name the relays somebody thought of. `x-made-up`
    is in this list on purpose: it is the proof that the mechanism is an
    allowlist and not a longer denylist, and it is the case a future proxy adds.
    """
    missed_by_the_denylist = (
        "X-Forwarded-Proto",
        "X-Forwarded-Port",
        "CF-Connecting-IPv6",
        "True-Client-IP",
    )
    for header in missed_by_the_denylist + (
        "CF-Connecting-IP",
        "X-Forwarded-For",
        "X-Real-IP",
        "Forwarded",
        "Via",
        "X-Made-Up-Header",
    ):
        r = client().post(
            "/api/call",
            json={"tool": READ_TOOL, "arguments": {}},
            headers={**seat_hdr(), header: "203.0.113.9"},
        )
        assert r.status_code == 401, f"{header} did not deny"
        assert _reason(extra={header.lower(): "203.0.113.9"}) == "relayed"
        assert header.lower() in r.json()["detail"], "the 401 must name the header"
    assert not calls


def test_the_headers_a_real_client_sends_are_allowed(registry, calls):
    """The allowlist's other edge: deny everything is not a fix, it is an
    outage. curl over a Unix socket sends these, and a 401 on `expect` would
    break exactly the writes >1 KiB that matter most (curl switches to
    100-continue above ~1 KiB, so a small-payload test would never see it)."""
    r = client().post(
        "/api/call",
        json={"tool": READ_TOOL, "arguments": {}},
        headers={
            **seat_hdr(),
            "Host": "localhost",
            "User-Agent": "curl/8.7.1",
            "Accept": "*/*",
            "Content-Type": "application/json",
            "Expect": "100-continue",
        },
    )
    assert r.status_code == 200, r.text


def test_unknown_seat_is_refused(registry, calls):
    """A process genuinely seated as something Anthony never registered. The
    env and the header AGREE here — that is deliberate, so the denial comes
    from the registry and not from the binding one check earlier."""
    stranger = "seat-that-was-never-seated"
    r = call(client(env_seat=stranger), READ_TOOL, seat_hdr(stranger))
    assert r.status_code == 401
    assert _reason(seat=stranger, verified=peer(stranger)) == "unknown_seat"
    assert not calls


def test_disabled_seat_is_refused(registry, calls):
    """Registered is not the same as enabled — this is the revocation lever.
    Env and header agree, so only `enabled` can be doing the refusing."""
    r = call(client(env_seat="retired-seat"), READ_TOOL, seat_hdr("retired-seat"))
    assert r.status_code == 401
    assert _reason(seat="retired-seat", verified=peer("retired-seat")) == "seat_disabled"
    assert not calls


def test_enabled_must_be_literally_true(registry, calls):
    """Truthy is not consent. "yes", 1 and "true" are all NOT enabled."""
    for value in ("true", 1, "yes", None):
        registry({SEAT: {"enabled": value}})
        r = call(client(), READ_TOOL, seat_hdr())
        assert r.status_code == 401, f"enabled={value!r} was accepted"
    assert not calls


def test_missing_registry_denies_everything(registry, calls):
    """Absence is the off switch, never 'no restrictions'. The feature is inert
    until Anthony creates the file — that is the deploy step, and deleting the
    file is the kill switch.

    ASSERTED ON THE SPECIFIC GUARD, not just on the 401. Written the obvious way
    (`assert "registry" in detail`) this test PASSED with the absence check
    deleted — a None registry then fell through to the unknown-seat branch,
    whose message also contains the word "registry". Fail-closed by luck reads
    identical to fail-closed by design, and only a falsifier run tells them
    apart. `_reason` reads the machine word, which is unambiguous.
    """
    registry.path.unlink()
    r = call(client(), READ_TOOL, seat_hdr())
    assert r.status_code == 401
    assert _reason(READ_TOOL) == "no_registry"
    assert not calls


def test_malformed_registry_denies_everything(registry, calls):
    """A truncated write must not open the door — and must be diagnosed as a
    registry fault, not mistaken for an unregistered seat."""
    for junk in ("", "{", "[]", '{"seats": "everyone"}', '{"no_seats_key": 1}'):
        registry.path.write_text(junk)
        r = call(client(), READ_TOOL, seat_hdr())
        assert r.status_code == 401, f"registry {junk!r} was accepted"
        assert _reason(READ_TOOL) == "no_registry", f"registry {junk!r} misdiagnosed"
    assert not calls


def test_no_seat_header_is_the_old_401(registry, calls):
    """No bearer, no seat header — byte-for-byte the pre-existing behaviour."""
    r = client().post("/api/call", json={"tool": READ_TOOL, "arguments": {}})
    assert r.status_code == 401
    assert "Bearer" in r.json()["detail"]


# ── Scope ───────────────────────────────────────────────────────────────────


def test_governance_tool_is_denied_to_a_seat(registry, calls, surface):
    """Denied AS GOVERNANCE, by name — not incidentally.

    Assert on the REASON the code gives, not just the 403. Several rules refuse
    a tool, and a test that only reads the status code passes when the tool
    stops being published for an unrelated reason — which would mean the
    governance list had quietly stopped being load-bearing without anything
    going red.
    """
    for tool in ("set_policy", "open_protected_record", "resolve_thread", "govern"):
        r = call(client(), tool, seat_hdr())
        assert r.status_code == 403, f"{tool} reached the stack"
        assert r.json()["failure_class"] == "scope"
        assert si.seat_tool_allowed(tool, surface) == (False, "governance"), tool
    assert not calls


def test_governance_is_checked_before_publication(registry, calls, surface):
    """⚠ THE ORDER CHANGED IN THIS RELEASE, AND THE CHANGE IS THE TEST.

    `open_protected_record`, `resolve_thread`, `govern` and `retire_hypothesis`
    are governance names the stack RETIRED on 2026-09-06, so they are no longer
    published. Under the previous order (publication first) each would now be
    refused `unpublished` — a word that reads as "this tool does not exist"
    about tools that very much do and are RESERVED. The reason a caller reads
    must be the one still true after the next stack release.
    """
    for tool in ("open_protected_record", "resolve_thread", "govern", "retire_hypothesis"):
        assert tool not in surface.published, f"{tool} is published; premise gone"
        assert si.seat_tool_allowed(tool, surface) == (False, "governance"), tool


def test_a_governance_tool_is_denied_however_it_is_classified_elsewhere(monkeypatch, surface):
    """The scenario the explicit list exists for: someone reclassifies a
    governance tool somewhere else in the codebase. SEAT_NEVER_TOOLS must still
    hold, because it is the only list that is ABOUT governance."""
    monkeypatch.setitem(st.TOOL_SCOPES, "set_policy", "write")
    assert si.seat_tool_allowed("set_policy", surface) == (False, "governance")
    assert "set_policy" not in si.seat_allowed_tools(surface)


def test_session_lifecycle_tools_stay_as_they_were(registry, calls, surface):
    """ANTHONY'S RULING, the clause that is a NON-change: "close_session /
    spiral_inherit stay as they were."

    They mutate GLOBAL spiral state — the session id and phase every other seat
    then reads — so widening the surface to all studio seats does not reach
    them. This test exists because it is the easiest clause to lose while
    implementing the widening around it.
    """
    for tool in ("close_session", "spiral_inherit"):
        assert si.seat_tool_allowed(tool, surface) == (False, "governance"), tool
        assert call(client(), tool, seat_hdr()).status_code == 403
    assert not calls


def test_the_ruling_widened_the_surface_to_the_published_tools(registry, calls, surface):
    """THE OWNER'S RULING, 2026-09-06: a seat on his own machine is trusted
    with the published surface, not treated as a scoped visitor.

    THE SHAPE, now with ONE subtraction: allowed = published - governance.
    Asserted as the equation, not as a hand-copied list, so a change to either
    input moves the surface and this test follows it.
    """
    allowed = set(si.seat_allowed_tools(surface))
    assert allowed == surface.published - si.SEAT_NEVER_TOOLS
    old_surface = {t for t, sc in st.TOOL_SCOPES.items() if sc in ("read", "write")}
    # Was "len(allowed) > 2 * len(old_surface)": true at 50 against 20, and
    # turned false only by the stack's version-2 retirement (2026-12-02),
    # which took thirteen tools from the published surface (37 allowed against
    # 19 granted). The ruling's claim is that a seat is wider than a session
    # grant, so that is what is asserted: everything a grant reaches, and more.
    assert old_surface < allowed, "the ruling widened the surface"


def test_a_seat_is_never_narrower_than_a_session_grant(registry, calls, surface):
    """⚠ THIS TEST USED TO ASSERT THE OPPOSITE, AND THAT IS THE POINT.

    The previous release pinned an honest defect under the name
    `test_the_widening_also_NARROWS_in_exactly_two_places`: subtracting a
    census-derived RETIRED set took `ask_scribe` and `reflection_ack` away from
    seats while a scoped session grant could still call them, so a seated
    Studio terminal - the thing Anthony called TRUSTED - reached two fewer
    tools than an outside visitor. Backwards on its face, and left visible
    rather than fixed by someone's judgement, because the census was not the
    stack's decision to make.

    Deleting the census closed it in the only honest direction: those two names
    are now denied because THE STACK retired them, and a session grant calling
    them gets a retired-tool error from the stack. The invariant that survives,
    and the one HQ decision D2 names: on any tool the stack actually PUBLISHES,
    a seat is never narrower than a read+write session grant.

    ⚠ AMENDED 2026-09-06 (this lane). The two closing assertions used to read
    `{"ask_scribe", "reflection_ack"} <= session_grant` — they pinned the LAST
    residue of the defect: the grant map still OFFERED two names the stack had
    stopped serving, so a scoped seat saw them on GET /api/tools and was
    refused on every call. The grants are now gone from `TOOL_SCOPES`, so the
    assertion is inverted rather than deleted; `tests/test_session_scope_retirement.py`
    is where the general form of it now lives.
    """
    session_grant = {t for t, sc in st.TOOL_SCOPES.items() if sc in ("read", "write")}
    published_grant = session_grant & surface.published
    assert published_grant, "the premise is gone: the grant map publishes nothing"
    lost = published_grant - set(si.seat_allowed_tools(surface))
    assert lost == set(), (
        "a seated Studio terminal reaches fewer PUBLISHED tools than a scoped "
        f"outside visitor: {sorted(lost)}"
    )
    # ...and the two names the old defect was about are gone from BOTH sides
    # now: the stack retired them, and the grant map no longer offers them.
    assert {"ask_scribe", "reflection_ack"} <= surface.retired
    assert {"ask_scribe", "reflection_ack"}.isdisjoint(session_grant)


def test_tools_the_old_scope_map_never_carried_are_now_reachable(registry, calls, surface):
    """The ruling in its concrete form. Each of these was master-only by
    default-deny an hour ago; each is an ordinary act for a seated terminal.

    where_did_i_leave_off is the headline: every arriving seat is instructed to
    call it, and no seat but the master could.
    """
    for tool in (
        "where_did_i_leave_off",
        "record_catch",
        "record_learning",
        "supersede_insight",
        "thread_touch",
        "self_model",
        "the_ground",
        "signals_summary",
    ):
        assert si.seat_tool_allowed(tool, surface) == (True, "ok"), tool
        assert call(client(), tool, seat_hdr()).status_code == 200, tool
    assert len(calls) == 8


def test_a_seat_is_never_narrower_than_a_session_grant_on_published_since_pin(registry, calls):
    """D2 for the tools the pin cannot see. Its sibling above,
    `test_a_seat_is_never_narrower_than_a_session_grant`, decides on
    PINNED_SURFACE, so `session_grant & surface.published` drops every
    PUBLISHED_SINCE_PIN tool and can never fire for one. Here the surface is the
    pin PLUS the dated exception set, and BOTH halves of the seat path are
    checked: the policy (seat_tool_allowed) and the containment class
    (unclassified_refusal, which bridge.py applies after it). Written for
    `descend`, red here before its TOOL_CLASSES row; since release 1.23.0
    descend is IN the pin (that sibling checks its policy half,
    tests/test_seat_protected.py its class), the set is empty, and this skips
    until the next published-since-pin tool is granted.
    """
    widened = si.Surface(
        PINNED_PUBLISHED | PUBLISHED_SINCE_PIN, PINNED_RETIRED, "pin + PUBLISHED_SINCE_PIN"
    )
    session_grant = {t for t, sc in st.TOOL_SCOPES.items() if sc in ("read", "write")}
    since_pin_granted = session_grant & PUBLISHED_SINCE_PIN
    if not since_pin_granted:
        pytest.skip("no published-since-pin exceptions at this pin (release 1.23.0)")
    for tool in sorted(since_pin_granted):
        assert si.seat_tool_allowed(tool, widened) == (True, "ok"), tool
        assert si.unclassified_refusal(tool) is None, f"seat refuses {tool}: unclassified"


def test_signal_ack_is_a_watch_seats_ordinary_act(registry, calls, surface, stack_channel):
    """D1. The seat surface shipped with `signal_ack` on SEAT_NEVER_TOOLS, and
    `signal_ack` shipped DENIED as governance, on the stack's own `govern`
    category. Acknowledging a signal is what a watch seat exists to do."""
    assert "signal_ack" not in si.SEAT_NEVER_TOOLS
    assert si.seat_tool_allowed("signal_ack", surface) == (True, "ok")
    r = call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged")
    assert r.status_code == 200
    assert calls[0][0] == "signal_ack"


def test_the_verified_seat_travels_as_a_header_not_as_an_argument(
    registry, calls, surface, stack_channel
):
    """D1 AS RE-AMENDED, HQ round 3 — and the amendment is the security property.

    The first implementation injected `actor_seat` into signal_ack's arguments
    and the stack trusted it "because the bridge overwrites it". An ARGUMENT is
    a channel every caller can write to, so that trust rested on the bridge
    being the only writer — not a property the stack can check. The second
    moved it to an in-process contextvar, which could not cross the SSE hop at
    all. It now rides the per-call SSE session as `X-Sovereign-Seat`, set by
    this bridge from the identity it verified against the kernel.

    Asserted BOTH ways: the dispatch is handed the verified seat, and no
    closer-shaped argument is on the call.
    """
    call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acted", reason="fixed")
    assert calls.seats == [SEAT], "the dispatch was not handed the verified seat"
    assert calls[0][1] == {"signal_id": "sig-1", "state": "acted", "reason": "fixed"}


def test_the_seat_header_is_on_the_wire_and_the_credential_is_still_there(sse_headers):
    """The transport-level proof. The header must reach `sse_client`, and
    merging it must not drop the bridge's own Authorization header — a channel
    that quietly costs you your credential is a different outage."""
    _run(bridge.call_mcp_tool("signal_ack", {}, seat=SEAT))
    assert len(sse_headers) == 1
    sent = sse_headers[0]["headers"]
    assert sent[bridge.SEAT_HEADER] == SEAT
    for key, value in (bridge._MCP_SSE_HEADERS or {}).items():
        assert sent[key] == value, "merging the seat dropped the bridge's own header"


def test_a_call_with_no_seat_sends_no_seat_header(sse_headers):
    """⚠ ABSENT, NOT EMPTY, NOT None. A stack that validates the header would
    reject a blank one loudly, but a stack that merely reads it would take
    `""` for an identity. A call with no seat must be indistinguishable from a
    caller that has never heard of seats."""
    _run(bridge.call_mcp_tool("recall_insights", {}))
    sent = sse_headers[0]["headers"]
    assert sent is None or bridge.SEAT_HEADER not in sent
    assert bridge._mcp_headers_for(None) is bridge._MCP_SSE_HEADERS


def test_one_seats_header_does_not_leak_onto_the_next_call(sse_headers):
    """The module-level header dict must not be mutated. If it were, the first
    seat call would seat every later call — bearer traffic included — and the
    failure would be invisible until the wrong seat appeared in a record."""
    _run(bridge.call_mcp_tool("signal_ack", {}, seat=SEAT))
    _run(bridge.call_mcp_tool("recall_insights", {}))
    assert bridge.SEAT_HEADER not in (sse_headers[1]["headers"] or {})
    assert bridge.SEAT_HEADER not in (bridge._MCP_SSE_HEADERS or {})


def test_a_client_cannot_reach_the_channel_by_sending_the_header_itself(
    registry, calls, surface, stack_channel
):
    """The inbound `X-Sovereign-Seat` is a DECLARATION checked against the
    kernel peer; the outbound one is this bridge's ASSERTION. They share a name
    and nothing else. A process seated as one identity that declares another is
    refused at the door — this pins that the refusal happens BEFORE anything is
    put on the wire."""
    r = call(
        client(env_seat="hq-claude-studio"), "signal_ack", seat_hdr(SEAT),
        signal_id="sig-1", state="acknowledged",
    )
    assert r.status_code == 401, "a mismatched seat was not stopped at the door"
    assert not calls, "a mismatched seat reached the stack"


def test_a_client_supplied_actor_is_refused_not_overwritten(
    registry, calls, surface, stack_channel
):
    """Five names, each an attempt to name the closer. Refused, not silently
    replaced: overwriting leaves the caller believing it named the actor, and
    the difference only surfaces later when the record says someone else."""
    for name in si.SEAT_ACTOR_FORBIDDEN_ARGS:
        r = call(
            client(), "signal_ack", seat_hdr(),
            signal_id="sig-1", state="acknowledged", **{name: "hq-claude-studio"},
        )
        assert r.status_code == 403, f"{name!r} was accepted"
        assert name in r.json()["detail"], name
    assert not calls, "a call carrying a forged actor reached the stack"


def test_signal_ack_is_refused_when_the_stack_advertises_no_channel(
    registry, calls, surface, stack_channel
):
    """FAIL CLOSED AGAINST A STACK THAT DOES NOT READ THE HEADER.

    An older stack falls back to its own shared spiral session, so the record
    would name the SERVER as the closer while returning 200. Refusing is the
    honest answer, and the reason names what was actually read rather than
    asserting an absence.
    """
    stack_channel["payload"] = {"version": "1.7.0"}
    r = call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged")
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert "carries no caller_identity_channel field" in detail
    assert si.CALLER_CHANNEL_NAME in detail
    assert not calls
    # ...and it is signal_ack ONLY. A stack that cannot carry an identity must
    # not take the rest of the seat surface down with it.
    assert call(client(), "recall_insights", seat_hdr()).status_code == 200


def test_a_channel_by_another_name_is_not_this_channel(
    registry, calls, surface, stack_channel
):
    """EXACT MATCH, NOT A FAMILY RESEMBLANCE. A stack reading identity from
    somewhere else is a stack this bridge is not speaking to, and admitting a
    near-match is how a contract decays into a convention."""
    stack_channel["payload"] = {"caller_identity_channel": "x-sovereign-seat"}
    r = call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged")
    assert r.status_code == 403
    assert "'x-sovereign-seat'" in r.json()["detail"]
    assert not calls


def test_a_heartbeat_that_will_not_answer_is_a_refusal_not_a_permission(
    registry, calls, surface, stack_channel
):
    """⚠ THE UNANSWERABLE QUESTION LANDS ON THE SAME SIDE AS "NO". The guard
    cannot tell a stack that reads the header from one that does not if it
    cannot ask, and "I could not check" has to deny."""
    stack_channel["payload"] = RuntimeError("egress: connection refused")
    r = call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged")
    assert r.status_code == 403
    assert "did not answer" in r.json()["detail"]
    assert "connection refused" in r.json()["detail"]
    assert not calls


def test_the_advertisement_is_admitted_when_the_stack_carries_it(
    registry, calls, surface, stack_channel
):
    """The other direction, so the guard is not a permanent denial by accident."""
    assert stack_channel["payload"]["caller_identity_channel"] == si.CALLER_CHANNEL_NAME
    r = call(client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged")
    assert r.status_code == 200
    assert calls.seats == [SEAT]


def test_a_whitespace_near_match_is_not_the_channel(
    registry, calls, surface, stack_channel
):
    """⚠ REVIEW N3. `caller_channel()` used to `.strip()` the advertised value
    before comparing, so `" x-sovereign-seat-sse-header"` and
    `"x-sovereign-seat-sse-header\n"` both ADMITTED signal_ack and sent the
    verified seat header — whitespace near-matches passing a gate whose entire
    contract is an exact string.

    Normalising an identity contract on the reader's side is how "exact"
    quietly becomes "close enough", and the reader is precisely the party with
    no standing to decide what the writer meant. The value is kept exactly as
    received; only the DIAGNOSTIC uses repr(), so the whitespace is visible in
    the refusal instead of invisible in the comparison.
    """
    for near in (
        " " + si.CALLER_CHANNEL_NAME,
        si.CALLER_CHANNEL_NAME + "\n",
        si.CALLER_CHANNEL_NAME + " ",
        "\t" + si.CALLER_CHANNEL_NAME + "\r\n",
    ):
        si.reset_caller_channel_cache()
        stack_channel["payload"] = {"caller_identity_channel": near}
        r = call(
            client(), "signal_ack", seat_hdr(), signal_id="sig-1", state="acknowledged"
        )
        assert r.status_code == 403, repr(near)
        # the whitespace must be VISIBLE in the reason, not silently eaten
        assert repr(near) in r.json()["detail"], repr(near)
    assert not calls


def test_the_channel_ttl_cannot_be_extended_by_moving_the_wall_clock(
    registry, calls, surface, stack_channel, monkeypatch
):
    """⚠ REVIEW N3. The window is on `time.monotonic`, which cannot be set.

    The dangerous direction is a cached POSITIVE advertisement outliving the
    server that made it: that is the one state of this cache that ADMITS a
    call. If the TTL rode the wall clock, an NTP correction backwards would
    extend it silently. Driving `time.time` backwards by an hour here must not
    change when the guard re-asks; driving `time.monotonic` forward must.
    """
    call(client(), "signal_ack", seat_hdr(), signal_id="s", state="acknowledged")
    assert len(stack_channel["asked"]) == 1

    monkeypatch.setattr(time, "time", lambda: 0.0)  # wall clock yanked to 1970
    call(client(), "signal_ack", seat_hdr(), signal_id="s", state="acknowledged")
    assert len(stack_channel["asked"]) == 1, "the wall clock moved the window"

    base = time.monotonic()
    monkeypatch.setattr(
        time, "monotonic", lambda: base + si.CALLER_CHANNEL_CACHE_SECONDS + 1
    )
    call(client(), "signal_ack", seat_hdr(), signal_id="s", state="acknowledged")
    assert len(stack_channel["asked"]) == 2, "the monotonic window did not expire"


def test_the_advertisement_is_read_once_per_window_not_once_per_call(
    registry, calls, surface, stack_channel
):
    """A round trip in front of every seat call would make the guard a tax on
    ordinary traffic. Cached for CALLER_CHANNEL_CACHE_SECONDS."""
    for _ in range(3):
        r = call(client(), "signal_ack", seat_hdr(), signal_id="s", state="acknowledged")
        assert r.status_code == 200
    assert len(stack_channel["asked"]) == 1
    si.reset_caller_channel_cache()
    assert call(
        client(), "signal_ack", seat_hdr(), signal_id="s", state="acknowledged"
    ).status_code == 200
    assert len(stack_channel["asked"]) == 2


def test_the_guard_does_not_ask_the_stack_about_every_other_tool(
    registry, calls, surface, stack_channel
):
    """The channel is checked for the tools that need an identity. A read that
    stamps no closer must not pay for a heartbeat round trip."""
    assert call(client(), "recall_insights", seat_hdr()).status_code == 200
    assert stack_channel["asked"] == []


def test_a_seat_name_the_stack_would_refuse_is_never_put_on_the_wire(
    registry, calls, surface, stack_channel
):
    """⚠ THE BRIDGE CHOOSES THE VALUE, SO THE BRIDGE OWES THE CHECK.

    The stack refuses a `/sse` CONNECT whose `X-Sovereign-Seat` does not match
    its pattern — HTTP 400, the whole session. Correct on its side and
    catastrophic on ours if we send one anyway: a seat whose registry name has
    an underscore or a capital would lose EVERY tool, not just the one that
    needs an identity, and the reason would arrive as an opaque upstream 400
    saying nothing about seat names.

    So the header is withheld, the ordinary surface keeps working (those tools
    sign themselves with `source_instance`, not through this channel), and only
    `signal_ack` is refused — with a reason naming the name and the pattern.
    """
    bad = "HQ_Studio"
    registry({bad: {"substrate": "anthropic", "kind": "seated", "enabled": True}})
    c = client(env_seat=bad)

    r = call(c, "recall_insights", {"X-Sovereign-Seat": bad})
    assert r.status_code == 200, "an unusable seat name took down the whole surface"
    assert calls.seats == [None], "a name the stack would refuse went on the wire"

    r = call(
        c, "signal_ack", {"X-Sovereign-Seat": bad},
        signal_id="sig-1", state="acknowledged",
    )
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert bad in detail
    assert si.SEAT_HEADER_VALUE_RE.pattern in detail
    assert len(calls) == 1, "signal_ack was served without an identity"


def test_every_seat_name_this_house_uses_can_ride_the_channel():
    """The names actually in the registry, checked against the mirrored
    pattern, so the guard above is a tripwire and not a live denial."""
    for seat in (
        "grok-build-studio", "hq-claude-studio", "seat-codex",
        "dispatch-grok", "seat-grok", "dispatch-codex",
    ):
        assert si.seat_can_ride_the_channel(seat), seat
    for bad in ("HQ_Studio", "hq studio", "-leading", "ab", "x" * 65, "", None, 7):
        assert not si.seat_can_ride_the_channel(bad), bad


def test_the_mirrored_seat_pattern_still_matches_the_stacks_own():
    """⚠ THE DRIFT ALARM ON A COPIED CONSTANT. `SEAT_HEADER_VALUE_RE` mirrors
    `sovereign_stack.sse_server.SEAT_VALUE_RE`. A widening upstream only leaves
    this bridge stricter, which fails closed. A NARROWING upstream would make
    this bridge send names the stack now refuses, and every call from such a
    seat would start failing at connect. Read the real one and compare."""
    tree = stack_release_tree()
    if tree is None:
        pytest.skip(
            "the stack release worktree is not present, so the mirrored "
            "seat-name pattern cannot be checked against its source"
        )
    source = (tree / "sovereign_stack" / "sse_server.py").read_text()
    found = re.search(r'SEAT_VALUE_RE = re\.compile\(r"([^"]+)"\)', source)
    assert found, "the stack no longer declares SEAT_VALUE_RE where this test looks"
    assert found.group(1) == si.SEAT_HEADER_VALUE_RE.pattern, (
        "the bridge's mirrored seat-name pattern has drifted from the stack's: "
        f"stack={found.group(1)!r} bridge={si.SEAT_HEADER_VALUE_RE.pattern!r}"
    )


class _Resp:
    """The minimum of an httpx response the refusal reader touches."""

    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


def test_a_stack_refusal_at_connect_is_named_not_wrapped_in_taskgroup_text(
    sse_headers, monkeypatch
):
    """⚠ REVIEW N4. The SDK opens the transport inside an anyio TaskGroup, so a
    400 from the stack's `/sse` door reaches this bridge as "unhandled errors
    in a TaskGroup (1 sub-exception)". The operator is told nothing about seat
    names and goes looking for a network fault that is not there.

    A generic message over a cause the bridge knows exactly is a small
    fail-open of its own — not success reported over failure, but "something
    upstream" reported over "your seat name is refused".
    """
    detail = (
        "X-Sovereign-Seat 'guardian' is refused: it collides with a reserved "
        "ledger label (a scanner-written closer or a source producer)"
    )

    class _Refused(Exception):
        def __init__(self):
            super().__init__("400 Bad Request")
            self.response = _Resp(400, {"detail": detail})

    def boom(url, headers=None, **kwargs):
        raise ExceptionGroup("unhandled errors in a TaskGroup (1 sub-exception)", [_Refused()])

    monkeypatch.setattr(bridge, "sse_client", boom)
    out = _run(bridge.call_mcp_tool("recall_insights", {}, seat="guardian"))
    assert out["ok"] is False
    assert out["failure_class"] == "stack_refused_seat_name"
    assert out["upstream_status"] == 400
    assert detail in out["error"]
    assert "renamed in the registry" in out["error"]
    assert "TaskGroup" not in out["error"]


def test_a_refusal_that_is_not_about_the_seat_keeps_its_own_class(
    sse_headers, monkeypatch
):
    """Precision cuts both ways: a 4xx that says nothing about a seat must not
    be reported as a seat-name problem. It is still named as a refusal at
    connect rather than as an egress fault, because that is what it is."""

    class _Refused(Exception):
        def __init__(self):
            super().__init__("401 Unauthorized")
            self.response = _Resp(401, {"detail": "credential rejected"})

    def boom(url, headers=None, **kwargs):
        raise ExceptionGroup("unhandled errors in a TaskGroup (1 sub-exception)", [_Refused()])

    monkeypatch.setattr(bridge, "sse_client", boom)
    out = _run(bridge.call_mcp_tool("recall_insights", {}))
    assert out["failure_class"] == "stack_refused_session"
    assert out["upstream_status"] == 401
    assert "credential rejected" in out["error"]


def test_a_genuine_network_failure_is_still_egress(sse_headers, monkeypatch):
    """The N4 reader must not swallow the ordinary case. A connection refused
    is an egress fault and stays one — a new specific class that quietly
    reclassifies every failure would be worse than the generic text it
    replaced."""

    def boom(url, headers=None, **kwargs):
        raise ConnectionRefusedError("[Errno 61] Connection refused")

    monkeypatch.setattr(bridge, "sse_client", boom)
    out = _run(bridge.call_mcp_tool("recall_insights", {}))
    assert out["failure_class"] == "egress"
    assert "upstream_status" not in out


def test_the_refusal_reader_does_not_spin_on_a_cyclic_exception_chain():
    """`_leaf_exceptions` follows __cause__ and __context__, which a badly
    chained exception can make cyclic. Bounded by identity, so a diagnostic
    helper cannot hang the request it is trying to explain."""
    a = RuntimeError("a")
    b = RuntimeError("b")
    a.__cause__ = b
    b.__cause__ = a
    leaves = list(bridge._leaf_exceptions(a))
    assert {str(x) for x in leaves} == {"a", "b"}
    assert bridge._connect_refusal(a) is None


def test_a_bearer_call_carries_no_seat_and_no_actor(
    registry, calls, surface, stack_channel
):
    """THE GUARD D1 SAYS TO KEEP. A request with an Authorization header is
    decided by the bearer path and never reaches resolve_seat, so nothing is
    sent: no seat header, no injected argument, and the stack falls back to its
    own identity resolution. Adding X-Sovereign-Seat to a bearer call must not
    buy a verified-looking actor."""
    r = call(
        client(),
        "signal_ack",
        {**seat_hdr(), "Authorization": f"Bearer {MASTER}"},
        signal_id="sig-1",
        state="acknowledged",
    )
    assert r.status_code == 200
    assert calls.seats == [None], "a bearer call named a seat to the stack"
    assert calls[0][1] == {"signal_id": "sig-1", "state": "acknowledged"}


def test_resolve_thread_by_id_is_a_seats_ordinary_act(registry, calls, surface):
    """The ruling names this one explicitly: keep it ALLOWED. Closing a thread
    by its id is authorship. Bare `resolve_thread` - which resolves by MATCH,
    across threads a seat may not own - stays governance."""
    assert si.seat_tool_allowed("resolve_thread_by_id", surface) == (True, "ok")
    assert si.seat_tool_allowed("resolve_thread", surface) == (False, "governance")
    assert call(client(), "resolve_thread_by_id", seat_hdr()).status_code == 200


def test_a_tool_the_stack_retired_is_denied_as_retired(registry, calls, surface):
    """"minus anything the stack retires" - and it is now the STACK saying so.

    The reason word changed from `retired_unused_30d` to `retired` because what
    is being reported changed: this bridge no longer measures 30-day disuse and
    calls it retirement. It reads `RETIRED_TOOLS` off the stack's own registry.
    """
    allowed, reason = si.seat_tool_allowed("synthesize_now", surface)
    assert (allowed, reason) == (False, "retired")
    r = call(client(), "synthesize_now", seat_hdr())
    assert r.status_code == 403
    assert "retired by the stack itself" in r.json()["detail"]
    assert not calls


def test_a_tool_the_stack_adds_later_is_denied_until_it_publishes_it(registry, calls, surface):
    """DEFAULT-DENY SURVIVED THE WIDENING, and this is the proof. The base set
    is what the stack PUBLISHES, so a name nothing publishes is refused."""
    assert si.seat_tool_allowed("some_tool_invented_next_week", surface) == (
        False,
        "unpublished",
    )
    r = call(client(), "some_tool_invented_next_week", seat_hdr())
    assert r.status_code == 403
    assert not calls


def test_the_pinned_surface_is_the_stack_release(registry, calls):
    """⚠ THE ONE TEST THAT CHECKS THE COPY. Everything above decides against
    PINNED_SURFACE; this asserts PINNED_SURFACE is what the stack release
    actually publishes, measured from its source in a subprocess.

    HQ decision D10: the test this replaces
    (`test_the_published_surface_matches_the_stack_release_it_shipped_beside`)
    asserted three CARDINALITIES - 100 / 48 / 52 - against a constant defined
    in the same repo. Three numbers agreeing with themselves is not an
    inventory comparison, and it would have stayed green through any rename
    that preserved the count.

    Skips rather than fails when the stack source is absent: a bridge checkout
    without its companion repo is a legitimate state, and a red suite for it
    teaches people to ignore a red suite.
    """
    published, retired, tree = release_stack_surface()
    assert published == PINNED_PUBLISHED, (
        f"the pinned published surface has drifted from {tree}: "
        f"missing {sorted(published - PINNED_PUBLISHED)}, "
        f"stale {sorted(PINNED_PUBLISHED - published)}"
    )
    assert retired == PINNED_RETIRED, (
        f"the pinned retired set has drifted from {tree}: "
        f"missing {sorted(retired - PINNED_RETIRED)}, "
        f"stale {sorted(PINNED_RETIRED - retired)}"
    )


def test_the_seat_reaches_37_of_the_40_published_tools(registry, calls, surface):
    """HQ decision D10's expected arithmetic, after admitting signal_ack, moved
    with the pin to the version-2 tool retirement (2026-12-02): 37 allowed / 3
    governance-denied of 40 published. At release 1.23.0 it was 50 of 53 (the
    thirteen version-2 retirements were all seat-reachable reads or the
    post-fix watch, none of them governance); at release/2026-09-06 it was 49 of 52, and
    the one name between those two pins is `descend`, which a seat reaches.

    The three are named, not counted: a count alone would survive swapping one
    denial for another.
    """
    allowed = si.seat_allowed_tools(surface)
    denied = si.seat_denied_tools(surface)
    assert len(surface.published) == 40
    assert len(allowed) == 37, sorted(set(surface.published) - set(allowed))
    assert "descend" in allowed
    assert [t for t, _ in denied] == ["close_session", "set_policy", "spiral_inherit"]
    assert {r for _, r in denied} == {"governance"}


# ── Signing ─────────────────────────────────────────────────────────────────


def test_write_is_signed_with_the_seat_id(registry, calls):
    call(client(), WRITE_TOOL, seat_hdr(), content="c", domain="d")
    assert calls[0][1]["source_instance"] == SEAT


def test_a_seat_cannot_claim_another_identity(registry, calls):
    """OVERRIDE, not setdefault. The body says HQ; the verified header says
    grok. The header wins, because the header is what the bridge checked."""
    call(
        client(),
        WRITE_TOOL,
        seat_hdr(),
        content="c",
        domain="d",
        source_instance="hq-claude-studio",
    )
    assert calls[0][1]["source_instance"] == SEAT


def test_reads_that_declare_source_instance_are_signed_too(registry, calls):
    call(client(), "arrive_lineage", seat_hdr())
    assert calls[0][1]["source_instance"] == SEAT


def test_unsignable_tools_are_never_injected_into(registry, calls, surface):
    """Injecting source_instance into a tool that does not declare it is a hard
    ValueError upstream (_reject_unknown_params) or — worse — a SILENT DROP.

    The ruling widened the surface, so these tools are now ALLOWED where they
    used to be denied. That makes this test more important, not less: the
    bridge must still not inject into them, because a bridge that believed it
    signed while the record landed unattributed is the exact fail-open
    record_insight lived under until 2026-08-28.
    """
    for tool in ("archive_exchange", "record_catch", "thread_touch", "supersede_insight"):
        assert si.seat_tool_allowed(tool, surface)[0] is True, tool
        args = si.sign_arguments(tool, {"content": "x", "source": "y"}, SEAT)
        assert "source_instance" not in args, tool
        # ...and the actor field is just as narrow: signal_ack only.
        assert "actor_seat" not in args, tool


def test_every_signable_tool_declares_source_instance_upstream(surface):
    """SEAT_SIGNABLE_TOOLS is a claim ABOUT THE STACK'S SCHEMAS, and a wrong
    entry here is a silent drop, not a loud error. So it is checked against the
    stack source rather than trusted — the constant was derived by parsing that
    source, and this re-derives it.

    Skips rather than fails when the stack tree is not on disk: a bridge
    checkout without its companion repo is a legitimate state, and turning that
    into a red suite would teach people to ignore a red suite.
    """
    import ast
    from pathlib import Path as _P

    # The Stack beside this bridge (one repository since 2026-12-01).
    candidates = [_P(__file__).resolve().parents[2] / "src" / "sovereign_stack" / "server.py"]
    server = next((p for p in candidates if p.exists()), None)
    if server is None:
        pytest.skip("sovereign-stack source not on disk")

    declaring = set()
    for node in ast.walk(ast.parse(server.read_text())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Tool":
            name = None
            declares = False
            for kw in node.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                    name = kw.value.value
                if kw.arg == "inputSchema" and "'source_instance'" in ast.dump(kw.value):
                    declares = True
            if name and declares:
                declaring.add(name)

    assert si.SEAT_SIGNABLE_TOOLS <= declaring, (
        "a tool is signed that the stack does not declare source_instance on — "
        "the bridge would believe it signed while the record landed unattributed: "
        f"{sorted(si.SEAT_SIGNABLE_TOOLS - declaring)}"
    )
    # ...and every allowed tool that CAN sign, does.
    signable_and_allowed = declaring & set(si.seat_allowed_tools(surface))
    assert signable_and_allowed <= si.SEAT_SIGNABLE_TOOLS, (
        "a tool the stack can attribute is going unsigned: "
        f"{sorted(signable_and_allowed - si.SEAT_SIGNABLE_TOOLS)}"
    )


# ── The other two auth paths are untouched ──────────────────────────────────


def test_bearer_wins_when_both_are_present(registry, calls):
    """No privilege escalation by adding a header: a master bearer PLUS a seat
    header is a master call, unsigned by the seat."""
    r = call(
        client(),
        "where_did_i_leave_off",
        {**seat_hdr(), "Authorization": f"Bearer {MASTER}"},
    )
    assert r.status_code == 200, "the master token lost reach it had"
    assert "source_instance" not in calls[0][1]


def test_a_bad_bearer_plus_a_seat_header_stays_a_bad_bearer(registry, calls):
    """THE ESCALATION THIS ORDERING EXISTS TO STOP. If the seat path were tried
    as a FALLBACK after a failed bearer, anyone holding a revoked or garbage
    token could recover the read+write surface by adding a guessable header.
    An Authorization header of ANY kind is decided by the bearer path alone."""
    r = call(
        client(),
        READ_TOOL,
        {**seat_hdr(), "Authorization": "Bearer svs_dead-token-that-does-not-exist"},
    )
    assert r.status_code == 403
    assert not calls


def test_master_path_is_unchanged(registry, calls):
    r = call(client(), READ_TOOL, {"Authorization": f"Bearer {MASTER}"})
    assert r.status_code == 200
    assert "source_instance" not in calls[0][1]


def test_writepath_auth_bypass_still_works(monkeypatch, calls):
    """tests/test_bridge_writepath.py bypasses auth with
    monkeypatch.setattr(bridge, "check_auth", lambda *a, **k: None). The new
    wrapper must keep routing through check_auth so that stays true — pinned
    here so a later refactor that short-circuits it fails loudly rather than
    quietly breaking a neighbouring suite."""
    monkeypatch.setattr(bridge, "check_auth", lambda *a, **k: None)
    r = client().post("/api/call", json={"tool": READ_TOOL, "arguments": {}})
    assert r.status_code == 200


# ── Audit ───────────────────────────────────────────────────────────────────


class _Collect(logging.Handler):
    """Keeps every record handed to it, once each, in order."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def _audit_lines(caplog, run):
    """The seat-auth records one `run()` produced, each counted once.

    ⚠ COUNTED ON A HANDLER ON THE `seat-auth` LOGGER ITSELF, NOT FROM caplog.
    The logger is non-propagating on purpose (seat_identity.py). These tests
    used to flip `propagate` on so caplog's root handler would see the records.
    pytest 9.2 also attaches caplog's handler directly to every logger that is
    non-propagating when a test starts (`catching_logs.__enter__`), so with the
    flip each record reached caplog twice, by both routes, and one request
    looked like two audit lines. The bridge never wrote two (see
    test_one_request_writes_one_line_where_the_line_is_written). A handler of
    our own on the logger, with `propagate` left as the bridge set it, sees
    each record exactly once under every pytest. `caplog` stays in the
    signature so the callers' fixtures are unchanged; it is not read.
    """
    collect = _Collect()
    si.audit_log.addHandler(collect)
    try:
        run()
    finally:
        si.audit_log.removeHandler(collect)
    return [r.getMessage() for r in collect.records]


def test_every_seat_request_emits_one_audit_line(registry, calls, caplog):
    """Allowed AND denied. An audit trail that records refusals but not grants
    is the wrong half — and 'allowed' is the line that would vanish if this
    logger were left to the root config (bridge.py sets none, so lastResort
    emits WARNING and above only)."""
    stranger = "seat-that-was-never-seated"

    def run():
        call(client(), READ_TOOL, seat_hdr())
        call(client(), "set_policy", seat_hdr())
        call(client(env_seat=stranger), READ_TOOL, seat_hdr(stranger))

    lines = _audit_lines(caplog, run)
    assert len(lines) == 3
    # Fields are repr()'d now — see test_a_forged_audit_line_is_impossible.
    # The pid is on the line because attribution is the asset: the seat STRING
    # is what was already untrustworthy, the pid is what the kernel vouched for.
    assert f"seat='{SEAT}' pid=" in lines[0]
    assert f"tool='{READ_TOOL}' outcome='allowed' reason='ok'" in lines[0]
    assert f"pid='{os.getpid()}'" in lines[0], "the vouched pid was dropped"
    assert "outcome='denied' reason='governance'" in lines[1]
    assert "outcome='denied' reason='unknown_seat'" in lines[2]
    assert MASTER not in "".join(lines)


def test_one_request_writes_one_line_where_the_line_is_written(registry, calls):
    """ONE REQUEST, ONE AUDIT LINE, counted at the place the line is written.

    The bridge's audit line leaves through ONE handler: the stderr handler
    seat_identity.py puts on the `seat-auth` logger (launchd collects stderr).
    This test points that same handler at a buffer, sends one allowed and one
    denied seat request, and counts the newlines it actually wrote: two
    requests, two lines. It also holds the other way a line could be written
    twice: the logger stays non-propagating, and nothing of it reaches a
    handler on the root logger, where a host's logging setup would write it
    again.
    """
    written = [h for h in si.audit_log.handlers if type(h) is logging.StreamHandler]
    assert len(written) == 1, "the audit logger should carry exactly its own stderr handler"
    root_seen = _Collect()
    root = logging.getLogger()
    buf = io.StringIO()
    old_stream = written[0].setStream(buf)
    root.addHandler(root_seen)
    try:
        call(client(), READ_TOOL, seat_hdr())
        call(client(), "set_policy", seat_hdr())
    finally:
        root.removeHandler(root_seen)
        written[0].setStream(old_stream)

    lines = buf.getvalue().splitlines()
    assert buf.getvalue().count("\n") == 2, f"two requests, expected two lines: {lines!r}"
    assert "outcome='allowed' reason='ok'" in lines[0]
    assert "outcome='denied' reason='governance'" in lines[1]
    assert si.audit_log.propagate is False, "the audit logger must not hand its lines on"
    assert not [r for r in root_seen.records if r.name == "seat-auth"], (
        "an audit record reached the root logger, so a host's logging setup would write it twice"
    )


def test_the_audit_line_names_all_three_pids(registry, calls, caplog, surface):
    """HQ DECISION D6, from review F2 — THE README PROMISED THIS AND THE CODE
    DID NOT KEEP IT.

    README.md said the connection's opener "is recorded only as `accept_pid` in
    the audit line". It was not. `accept_pid` and `seat_pid` survived in the
    protocol extension and died at the auth context; the audit line carried the
    sender's pid alone. A promise in the documentation that the code does not
    keep is worse than a missing field, because the next reader believes the
    forensics exist and does not go looking.

    The three answer different questions and only together tell the story:
      pid        — who SENT this request (decides the call).
      seat_pid   — whose ENVIRONMENT named the seat. Differs from pid when the
                   seat was INHERITED rather than declared.
      accept_pid — who OPENED the connection. Differs from pid exactly when the
                   descriptor changed hands, which is F2's signature.
    """
    verified = peer(SEAT, pid=4242, seat_pid=4200, accept_pid=4100)
    lines = _audit_lines(
        caplog, lambda: call(client(verified=verified), READ_TOOL, seat_hdr())
    )
    assert len(lines) == 1
    assert "pid='4242'" in lines[0], "the sender's pid was dropped"
    assert "seat_pid='4200'" in lines[0], "the environment-owning pid was dropped"
    assert "accept_pid='4100'" in lines[0], "the connection opener was dropped"
    assert "outcome='allowed'" in lines[0]


def test_a_denial_names_all_three_pids_too(registry, calls, caplog, surface):
    """⚠ THE DENIAL LINE IS WHERE THESE FIELDS EARN THEIR KEEP, so a forensic
    field that only appeared on success would be absent from every event worth
    investigating.

    `seat_mismatch` is precisely the case where accept_pid != pid is the
    explanation — a descriptor handed to a differently-seated process — and it
    is the one line a reader will come back to.
    """
    verified = peer("codex-astra-studio", pid=5555, seat_pid=5550, accept_pid=5500)
    lines = _audit_lines(
        caplog, lambda: call(client(verified=verified), READ_TOOL, seat_hdr(SEAT))
    )
    assert len(lines) == 1
    assert "outcome='denied' reason='seat_mismatch'" in lines[0]
    assert "pid='5555'" in lines[0]
    assert "seat_pid='5550'" in lines[0]
    assert "accept_pid='5500'" in lines[0]


def test_absent_pids_render_as_a_dash_not_as_a_guess(registry, calls, caplog, surface):
    """A TCP denial never resolved a peer, so there is nothing to name. `-` is
    the honest rendering; a zero or an empty string would read as a measured
    value of nothing."""
    lines = _audit_lines(
        caplog, lambda: tcp_client().post(
            "/api/call",
            json={"tool": READ_TOOL, "arguments": {}},
            headers=seat_hdr(),
        )
    )
    assert len(lines) == 1
    assert "pid=- seat_pid=- accept_pid=-" in lines[0]


def test_a_forged_audit_line_is_impossible(registry, calls, caplog):
    """P2 AUDIT, reproduced then closed. The Codex review's finding: a newline
    inside a tool name split one request's audit entry into two lines, so the
    second line could be forged audit text.

    That is not cosmetic. The audit surface's whole contract is ONE LINE PER
    REQUEST, so anything that can emit two can write a record of a request that
    never happened — a denial that reads as a grant, a seat that reads as
    another seat. Both interpolated fields are caller-controlled, so both are
    exercised here.

    ASSERTED ON THE NEWLINE COUNT, not on the prose. A test that checked for
    the injected text's absence would pass against an implementation that
    merely stripped that one string.
    """
    injection = "recall_insights\n2026-01-01 seat-auth seat='hq-claude-studio' outcome='allowed'"
    with caplog.at_level("INFO", logger="seat-auth"):
        si.audit_log.propagate = True
        try:
            call(client(), injection, seat_hdr())
            si.audit("seat\r\nforged", "tool\nforged", "allowed", "ok")
        finally:
            si.audit_log.propagate = False

    lines = [r.getMessage() for r in caplog.records if r.name == "seat-auth"]
    assert lines, "the injected request emitted no audit line at all"
    for line in lines:
        assert "\n" not in line and "\r" not in line, f"audit line broke in two: {line!r}"
    # And the escaped form is still legible — bounded, not blanked.
    assert "recall_insights" in lines[0]


def test_an_enormous_field_is_bounded(caplog):
    """The other half of bounding: escaping a megabyte of seat id still writes a
    megabyte to the log. Truncation is MARKED so a reader can tell a bounded
    field from a short one."""
    with caplog.at_level("INFO", logger="seat-auth"):
        si.audit_log.propagate = True
        try:
            si.audit("s" * 10000, "t" * 10000, "denied", "unknown_seat")
        finally:
            si.audit_log.propagate = False
    line = [r.getMessage() for r in caplog.records if r.name == "seat-auth"][0]
    assert len(line) < 1000, "an audit field was not bounded"
    assert "TRUNCATED" in line, "truncation must be visible, not silent"


# ── Registry parsing: every failure is a 401, never a 500 ───────────────────


def test_deeply_nested_registry_is_a_401_not_a_500(registry, calls):
    """P2 REGISTRY, first half. The Codex review's finding: a registry holding a
    very deeply nested array made the parser raise RecursionError, which was
    not caught, so the request got a 500 where it must get a 401.

    json.loads raises RecursionError on deep nesting, and RecursionError is NOT
    a ValueError, so it walked straight through the except clause. A 500 on the
    auth path is a fail-open in the sense that matters: it tells the caller the
    door is BROKEN rather than SHUT, it loses the audit line, and it is the one
    response a monitoring surface will treat as "our bug, retry later".

    The size cap is the real fix and the RecursionError catch is the belt, so
    this is asserted at BOTH sizes — a 10k-deep array is 20 KB and would sail
    under a size cap alone.
    """
    for depth in (10_000, 200):
        registry.path.write_text("[" * depth + "]" * depth)
        assert si.load_registry() is None, f"depth {depth} parsed as a registry"
        r = call(client(), READ_TOOL, seat_hdr())
        assert r.status_code == 401, f"depth {depth} did not return 401"
        assert _reason(READ_TOOL) == "no_registry"
    assert not calls


def test_duplicate_enabled_keys_cannot_re_enable_a_seat(registry, calls):
    """P2 REGISTRY, second half, and the nastier one. The finding: a seat entry
    with the enabled key written twice, false and then true, got a 200,
    because the last key won.

    json.loads is last-wins, so the DISABLING half was the half that got
    dropped, and Anthony's revocation lever could be defeated by appending to
    the file rather than editing it. There is no honest winner to pick, so the
    file is refused whole.
    """
    registry.path.write_text(
        '{"seats": {"%s": {"enabled": false, "enabled": true}}}' % SEAT
    )
    assert si.load_registry() is None, "a duplicate key parsed into a registry"
    r = call(client(), READ_TOOL, seat_hdr())
    assert r.status_code == 401, "a disabled seat was re-enabled by a duplicate key"
    assert _reason(READ_TOOL) == "no_registry"
    assert not calls


def test_an_oversized_registry_is_refused(registry, calls):
    """A registry is a hand-written list of a few terminals. Anything past
    64 KiB is not one, and parsing it is work an unauthenticated caller should
    never be able to make the bridge do."""
    registry.path.write_text(
        json.dumps({"seats": {SEAT: {"enabled": True, "pad": "x" * si.REGISTRY_MAX_BYTES}}})
    )
    assert si.load_registry() is None
    assert call(client(), READ_TOOL, seat_hdr()).status_code == 401
    assert not calls


# ── FINDING 3: the registry read must be bounded and must never block ───────


def test_a_fifo_registry_cannot_block_the_bridge(registry, calls):
    """FINDING 3, the half that was a live outage rather than a bypass.

    A real FIFO at registry.json reports st_size 0, so the size check passed;
    `read_text()` then BLOCKED until a writer appeared. load_registry is called
    synchronously inside the async request path, so one bad local file would
    have stalled the whole event loop — every route, every caller, not just
    seats. Astra's repro killed the reader after 0.5s.

    O_NONBLOCK makes the open fail instead of waiting, and the answer is the
    fail-closed one: no registry, deny.

    ⚠ GUARDED WITH SIGALRM, because the failure mode of a regression here is a
    HANG, not a red assertion, and a suite that hangs is a suite people stop
    running. This works precisely where the /dev/zero guard above could not:
    an open on a writerless FIFO blocks INTERRUPTIBLY, so the alarm lands and
    the test fails in five seconds with a message naming the defect. (The
    unbounded device read does not block — it succeeds, repeatedly, into
    memory — which is why that case is tested at the guard instead.)
    """
    registry.path.unlink()
    os.mkfifo(registry.path)

    def _blocked(signum, frame):
        raise AssertionError(
            "load_registry blocked on a FIFO — the open is not O_NONBLOCK, and in "
            "production this call is synchronous inside the async request path, so "
            "one bad local file stalls the whole event loop"
        )

    previous = signal.signal(signal.SIGALRM, _blocked)
    signal.alarm(5)
    try:
        started = time.monotonic()
        assert si.load_registry() is None
        assert time.monotonic() - started < 2.0, "load_registry blocked on a FIFO"
        assert call(client(), READ_TOOL, seat_hdr()).status_code == 401
        assert _reason(READ_TOOL) == "no_registry"
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        registry.path.unlink()
    assert not calls


def test_a_directory_where_the_registry_should_be_is_refused(registry):
    """The general form: the OPENED DESCRIPTOR must be a regular file. An
    fstat-based check covers every non-regular kind at once, including the ones
    nobody enumerated."""
    registry.path.unlink()
    registry.path.mkdir()
    try:
        assert si.load_registry() is None
    finally:
        registry.path.rmdir()


def test_the_descriptor_check_covers_a_character_device(registry, tmp_path):
    """A character device is the FIFO's quieter sibling: it does not block, it
    ANSWERS — forever. `/dev/zero` under an unbounded read returns NUL bytes
    until the reader dies.

    ⚠ THIS TEST DELIBERATELY DOES NOT CALL load_registry() ON /dev/zero, AND
    THE REASON IS A MEASUREMENT, NOT A HUNCH. Falsifying the fix — reverting
    load_registry to its `stat()` + `read_text()` shape and pointing it at
    /dev/zero — produced a process that grew to 7.6 GB resident and entered
    UNINTERRUPTIBLE wait, where SIGKILL takes minutes to land. Moving the read
    into a subprocess did not help: `subprocess.run(timeout=...)` kills the
    child and then WAITS for it, so the parent hangs on the same
    uninterruptible child. Measured twice, 2026-09-06, both times on this
    machine.

    A regression test that can wedge the runner and eat its memory teaches
    people to skip the suite, which is worse than the bug it catches. So the
    GUARD is tested rather than the HAZARD: the premise (that /dev/zero is not
    a regular file) and the guard (that a non-regular descriptor is refused)
    are asserted separately, and they are the same single S_ISREG check that
    the directory case above drives end to end. Nothing here can read a byte
    from a device.
    """
    import stat as _stat

    fd = os.open("/dev/zero", os.O_RDONLY | os.O_NONBLOCK)
    try:
        mode = os.fstat(fd).st_mode
    finally:
        os.close(fd)
    # The premise: this is exactly the classification the guard keys on.
    assert _stat.S_ISCHR(mode) and not _stat.S_ISREG(mode)

    # The guard: a non-regular descriptor is refused before any read happens.
    # Proven on a FIFO with a live writer, which is safe to open and yields
    # nothing — the read loop would return b"" immediately, so a failure here
    # is the S_ISREG check being gone, never a hang.
    fifo = tmp_path / "not-a-file"
    os.mkfifo(fifo)
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(OSError, match="not a regular file"):
            si._read_registry_bytes(fifo)
    finally:
        os.close(reader)
        fifo.unlink()


def test_the_size_cap_bounds_the_bytes_actually_read(registry, monkeypatch):
    """FINDING 3, the half that was a bypass.

    The finding: a race fixture reported a size of 1 byte at stat time, then
    served a valid registry of 65,599 bytes, over the 65,536-byte cap, and
    that registry was read and accepted. `stat()` was the ONLY size check, so a file that grew
    between the stat and the read sailed past it.

    The fixture lies about st_size exactly as the race would, and the read must
    refuse on the bytes that actually arrive.
    """
    oversized = json.dumps({"seats": {SEAT: {"enabled": True}}, "pad": "x" * si.REGISTRY_MAX_BYTES})
    assert len(oversized) > si.REGISTRY_MAX_BYTES
    registry.path.write_text(oversized)

    real_stat = Path.stat
    tiny = os.stat_result((0o100644, 0, 0, 1, 0, 0, 1, 0, 0, 0))
    monkeypatch.setattr(
        Path, "stat", lambda p, *a, **kw: tiny if p == registry.path else real_stat(p, *a, **kw)
    )
    assert si.load_registry() is None, "the cap was enforced on stat, not on the read"


def test_a_symlink_to_a_real_registry_is_followed_deliberately(registry, tmp_path):
    """The symlink POLICY, stated as a test rather than left to inference.

    Following a symlink whose target is a regular file within the cap is
    allowed on purpose — the file is Anthony's own kill switch and he may keep
    it wherever he likes. What the descriptor check closes is the dangerous
    half, above: a symlink to a FIFO or a device can no longer block or bypass.
    """
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps({"seats": {SEAT: {"enabled": True}}}))
    registry.path.unlink()
    os.symlink(real, registry.path)
    try:
        loaded = si.load_registry()
        assert loaded is not None and SEAT in loaded["seats"]
    finally:
        registry.path.unlink()


def test_a_registry_exactly_at_the_cap_still_loads(registry):
    """The falsifier for the bounded read: a cap that refuses everything would
    pass every test above. cap bytes load; cap+1 does not."""
    body = json.dumps({"seats": {SEAT: {"enabled": True}}})
    registry.path.write_text(body + " " * (si.REGISTRY_MAX_BYTES - len(body)))
    assert si.load_registry() is not None
    registry.path.write_text(registry.path.read_text() + " ")
    assert si.load_registry() is None


# ── FINDING 5: the denial must name the socket the bridge actually binds ────


def test_the_tcp_denial_names_the_socket_the_bridge_binds(registry):
    """FINDING 5. The denial said `<sovereign-root>/hq/seats/bridge.sock`; the
    bridge bound `hq/seats/sock/bridge.sock`. The wrong copy was the one in the
    error message — the only copy a locked-out caller ever reads.

    Asserted as an EQUALITY between the message and the bound path, not against
    a third hand-written literal, because a third copy is a third thing to
    drift.
    """
    try:
        si.resolve_seat(None, SEAT, {})
    except si.SeatDenied as denied:
        assert denied.reason == "not_socket"
        assert str(si.seat_socket_path()) in denied.detail
    else:  # pragma: no cover
        raise AssertionError("a TCP request was admitted to the seat path")

    assert bridge.seat_socket_path() == si.seat_socket_path()
    assert si.seat_socket_path().parts[-3:] == ("seats", "sock", "bridge.sock")


def test_the_socket_path_follows_sovereign_root(monkeypatch, tmp_path):
    """A module-level constant here would bind the LIVE path under test. Both
    copies must move together when SOVEREIGN_ROOT does."""
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    assert si.seat_socket_path() == tmp_path / "hq" / "seats" / "sock" / "bridge.sock"
    assert bridge.seat_socket_path() == si.seat_socket_path()


@pytest.mark.parametrize(
    "owner_env, who",
    [
        # His values: the text on the starting commit 6796640, byte for byte.
        ({"SOVEREIGN_OWNER_NAME": "Anthony", "SOVEREIGN_HOUSE_NAME": "the Temple of Two",
          "SOVEREIGN_OWNER_PRONOUNS": "he/him/his"}, "Anthony"),
        ({"SOVEREIGN_OWNER_NAME": "Mara Quill"}, "Mara Quill"),
        ({}, "the owner of this Stack"),
    ],
)
def test_the_unknown_seat_detail_names_the_owner_through_the_reader(
    registry, monkeypatch, owner_env, who
):
    """The owner-everywhere build (2026-12-01): who to ask comes from the
    owner reader; no owner set names nobody."""
    for key in ("SOVEREIGN_OWNER_NAME", "SOVEREIGN_HOUSE_NAME", "SOVEREIGN_OWNER_PRONOUNS"):
        monkeypatch.delenv(key, raising=False)
    for key, value in owner_env.items():
        monkeypatch.setenv(key, value)
    stranger = "seat-that-was-never-seated"
    with pytest.raises(si.SeatDenied) as denied:
        si.resolve_seat(peer(stranger), stranger, {})
    assert denied.value.reason == "unknown_seat"
    assert denied.value.detail == (
        f"Seat {stranger!r} is not in the seat registry. Ask {who} to "
        "seat you, or use the arrival flow: POST /api/arrival/request."
    )
