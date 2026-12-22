"""
Streamable HTTP MCP route for the Claude connector — the native surface with
a gated blast radius.

Transport: mcp.server.streamable_http (the current remote transport since MCP
spec 2025-03-26; the SSE transport the other bridges use is deprecated), in
STATELESS mode — one transport per request, no server-side session registry.
Stateless is a deliberate security choice, not a shortcut:

  - Every request re-validates the bearer at the door, so revocation and
    expiry take effect on the next request, not the next session.
  - The auth grant travels to the tool dispatch via a contextvar set in the
    request task; the SDK spawns the per-request server task from within
    that request task, so the contextvars copy is correct per request.
    (In stateful mode the server task is created once per SESSION at
    initialize time, which would freeze the first request's auth context —
    wrong for step-up, wrong for rotation.)
  - Unauthenticated requests are rejected BEFORE the session manager sees
    them, so discovery storms and junk requests (the #4030 shape) can never
    allocate transports or tasks.

Surface: a dedicated lowlevel Server ("sovereign-stack-claude") that delegates
list_tools and call_tool to the NATIVE handlers in sovereign_stack.server —
the full published surface (whatever list_tools publishes; 94 tools when this
was written, 40 since the version-2 retirement of 2026-12-02), not a
ring-filtered subset. The delegation wrapper
is where the destructive-tier gate lives; the native /sse and stdio transports
never pass through it.
"""

from __future__ import annotations

import contextvars
import json
import logging
import urllib.parse

from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import TextContent

from sovereign_stack.runway import static_guide_text

from . import elevation, oauth, tiers

logger = logging.getLogger(__name__)

# The authenticated grant for the current request, set by the ASGI gate before
# the session manager runs and inherited by the per-request server task.
_current_grant: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "claude_bridge_grant", default=None
)


def _native():
    """Late import of the native handlers — avoids import-order coupling with
    sse_server (which imports sovereign_stack.server before this package)."""
    from sovereign_stack.server import handle_tool, list_tools

    return list_tools, handle_tool


_registry_names: frozenset[str] | None = None


async def _known_tool(name: str) -> bool:
    """True iff `name` is a real tool in the live native registry. Cached — the
    registry is static after import. Used to reject fabricated tool names BEFORE
    tier classification, so an attacker cannot author the Door approval text via
    an arbitrary tool name (a bogus name never reaches the Door)."""
    global _registry_names
    if _registry_names is None:
        native_list_tools, _ = _native()
        tools = await native_list_tools()
        _registry_names = frozenset(t.name for t in tools)
    return name in _registry_names


def _err(payload: dict):
    return [TextContent(type="text", text=json.dumps(payload, indent=2))]


def _retired_answer(name: str) -> str | None:
    """The server's own retirement text for a name it RETIRED, or None.

    Added 2026-12-02 (version-2 build-out, rulings R4 A / R31 B). A seat on
    claude.ai keeps the tool list it was given when its connector was
    connected, so it can still call a name retired since. The OpenAI and Grok
    doors answer such a call with the server's retirement text
    (bridge_core.retired); this connector said "Unknown tool", which reads as
    a typo or a broken Stack. Same one source, same words, in process: the
    call is never proxied, classified, or pushed for a tap.

    Any failure to reach that source (import or otherwise) returns None, so
    the caller answers exactly as before (method_not_found), never an error of
    this function's own.
    """
    try:
        from bridge_core.retired import retired_name_answer

        return retired_name_answer(
            name, door="the Claude connector", callable_here=_registry_names or ()
        )
    except Exception:  # noqa: BLE001 — no retirement source: the old answer stands
        return None


# The guide as this server's MCP `instructions` (the runway, addendum 2,
# 2026-12-01): read by the client in the initialize result, before any tool.
claude_server: Server = Server("sovereign-stack-claude", instructions=static_guide_text())


@claude_server.list_tools()
async def claude_list_tools():
    native_list_tools, _ = _native()
    return await native_list_tools()


@claude_server.call_tool()
async def claude_call_tool(name: str, arguments: dict):
    arguments = arguments or {}
    grant = _current_grant.get()
    if grant is None:
        # The gate always sets a grant before handle_request; reaching this
        # means a wiring bug. Fail closed, loudly.
        logger.error("claude_call_tool reached with no grant bound — refusing %s", name)
        return _err(
            {
                "error": "no_grant_bound",
                "detail": "Internal gate error: no authenticated grant for this request.",
            }
        )

    # Reject fabricated tool names before anything else: a name that is not a
    # real registered tool never reaches the tier gate or the Door push.
    if not await _known_tool(name):
        # A name the server RETIRED gets the server's own retirement text,
        # still before the tier gate and the Door push: no tap is asked,
        # nothing is written, nothing reaches the native dispatcher. Every
        # other unknown name gets method_not_found exactly as before.
        retired = _retired_answer(name)
        if retired is not None:
            return [TextContent(type="text", text=retired)]
        return _err({"error": "method_not_found", "detail": f"Unknown tool: {name}"})

    seat = arguments.get("source_instance")
    if tiers.classify(name) == tiers.TIER_STEP_UP and tiers.waived_for_approved_seat(
        name, grant.get("owner_tapped") is True, seat, grant.get("owner_tapped_seats")
    ):
        # R6: the owner approved this connection by his own tap AND approved
        # this exact seat name on it by a later tap; both still in force (the
        # family is live). No new tap for the full door. Logged with the name,
        # so the trail shows whose handoffs the door signed.
        elevation.audit(
            "full_door_approved_seat",
            tool=name,
            seat=seat,
            family=grant.get("family_id", "")[:12],
            client=grant.get("client_id", "")[:20],
        )
    elif tiers.classify(name) == tiers.TIER_STEP_UP:
        # R6, the name shown whole (2026-12-02): only where a name can be
        # remembered (the full door, a connection carrying his authorize tap,
        # a name that is not a placeholder) does the summary put the name
        # first, whole and escaped (elevation.summarize_seat_call). Every other
        # call is summarized exactly as before. The argument hash is the same
        # either way, so what his tap binds is unchanged.
        rememberable_call = (
            name in tiers.APPROVED_CONNECTION_TOOLS
            and grant.get("owner_tapped") is True
            and oauth.rememberable_seat(seat)
        )
        shown_whole = False
        if rememberable_call:
            summary, req_hash, shown_whole = elevation.summarize_seat_call(name, arguments)
        else:
            summary, req_hash = elevation.summarize_and_hash(name, arguments)
        status = await elevation.ensure_elevation(
            tool=name,
            family_id=grant.get("family_id", ""),
            client_id=grant.get("client_id", ""),
            req_hash=req_hash,
            summary=summary,
        )
        if status.state != "active":
            # Structured refusal instead of an exception: the calling model
            # reads this, relays the pairing code to the human, and re-calls
            # the tool after approval. An MCP client cannot block on a human.
            # Fold in the per-tool WHY (e.g. where_did_i_leave_off taps because
            # it shows the whole working state and signs handoffs for its
            # reader; it CONSUMED them before the 2026-08-31 ledger) ahead of
            # the generic Door messaging, keeping the {error, tool, state,
            # pairing_code, detail} shape intact.
            detail = status.detail
            reason = tiers.step_up_reason(name)
            if reason:
                detail = f"{reason} {detail}"
            return _err(
                {
                    "error": "step_up_required",
                    "tool": name,
                    "state": status.state,
                    "pairing_code": status.code,
                    "detail": detail,
                }
            )
        # Consume the single-use elevation as we execute (per-use, not
        # per-window): the next call re-prompts for a fresh tap.
        tapped_summary = elevation.record_destructive_execution(
            tool=name,
            family_id=grant.get("family_id", ""),
            client_id=grant.get("client_id", ""),
            req_hash=req_hash,
        )
        # R6, per seat: his tap just approved this full-door call. If the
        # connection carries his authorize tap and the tap he just gave
        # showed this exact name whole, remember the name on the connection
        # so later full-door calls under it are not asked again. A
        # placeholder or missing name is never remembered.
        # The tap he confirmed must have shown THIS summary: a request made
        # under an older summary (one pending across a deploy) showed the name
        # cut, so it remembers nothing.
        shown_on_tap = shown_whole and tapped_summary == summary
        if rememberable_call and not shown_on_tap:
            # The bound was reached (elevation.SEAT_NAME_SHOWN_WHOLE_MAX_CHARS),
            # or the tap showed another summary: not remembered. Said here,
            # with the length, not the name.
            elevation.audit(
                "full_door_seat_not_remembered",
                tool=name,
                reason=(
                    "name longer than the tap shows whole"
                    if not shown_whole
                    else "the confirmed tap showed a different summary"
                ),
                seat_length=len(seat),
                bound=elevation.SEAT_NAME_SHOWN_WHOLE_MAX_CHARS,
                family=grant.get("family_id", "")[:12],
                client=grant.get("client_id", "")[:20],
            )
        if (
            rememberable_call
            and shown_on_tap
            and oauth.remember_family_seat(grant.get("family_id", ""), seat)
        ):
            elevation.audit(
                "full_door_seat_remembered",
                tool=name,
                seat=seat,
                family=grant.get("family_id", "")[:12],
                client=grant.get("client_id", "")[:20],
            )

    _, native_handle_tool = _native()
    return await native_handle_tool(name, arguments)


# One manager per process; run() must be entered exactly once, inside the
# sse_server lifespan. security_settings=None: DNS-rebinding protection stays
# off (status quo behind the Cloudflare tunnel); constructing a bare
# TransportSecuritySettings() would 421 everything — do not "enable" casually.
session_manager = StreamableHTTPSessionManager(
    app=claude_server,
    event_store=None,
    json_response=False,
    stateless=True,
    security_settings=None,
)


def _bearer_from_scope(scope: dict) -> str:
    """Header-only credential extraction (house rule for bridge paths: no
    ?token= query form — OAuth clients always send the Authorization header,
    and query strings leak into logs)."""
    headers = dict(scope.get("headers") or [])
    auth = headers.get(b"authorization", b"").decode("utf-8", errors="replace")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


async def handle_claude_mcp(scope, receive, send) -> None:
    """
    ASGI entry for POST/GET/DELETE /claude/mcp.

    Auth gate first (RFC 8707 enforcement point — load_valid_access refuses
    any token whose audience is not this endpoint), then the grant is bound
    for the request and the session manager takes over.
    """
    from bridge_core import send_401  # late import mirrors sse_server's pattern

    token = _bearer_from_scope(scope)
    record = oauth.load_valid_access(token)
    if record is None:
        # RFC 9728 path-insertion form — /.well-known/oauth-protected-resource
        # inserted between the host and the resource path. Derived from the
        # canonical resource URL itself so it stays correct under any
        # CLAUDE_BRIDGE_ISSUER override. A door that is not set up has no
        # canonical resource, and its refusal then names no address.
        metadata_url = None
        if oauth.CANONICAL_RESOURCE is not None:
            parts = urllib.parse.urlsplit(oauth.CANONICAL_RESOURCE)
            metadata_url = (
                f"{parts.scheme}://{parts.netloc}/.well-known/oauth-protected-resource{parts.path}"
            )
        await send_401(
            send,
            "Valid audience-bound Bearer token required for /claude/mcp",
            realm="Sovereign Stack Claude Bridge",
            resource_metadata_url=metadata_url,
        )
        return

    grant = {
        "family_id": record.get("family_id", ""),
        "client_id": record.get("client_id", ""),
        "scope": record.get("scope", ""),
        # The owner's own tap on this family's authorize, still in force
        # because `record` is live (R6, 2026-12-02). Read fresh per request.
        "owner_tapped": oauth.family_owner_tapped(record),
        # The seat names his later taps approved on this family (R6 per seat).
        "owner_tapped_seats": oauth.family_seats(record),
    }
    ctx_token = _current_grant.set(grant)
    try:
        await session_manager.handle_request(scope, receive, send)
    finally:
        # Resets only this request task's view; the spawned server task holds
        # its own contextvars copy for the lifetime of the request.
        _current_grant.reset(ctx_token)
