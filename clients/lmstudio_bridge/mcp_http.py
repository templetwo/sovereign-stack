"""
The /lmstudio/mcp door: MCP Streamable HTTP, stateless, READ ONLY, protected
records always held back.

THE ORDER EVERY REQUEST GOES THROUGH
  0. (sse_server) the per-source rate limit, before any work.
  1. The key gate (handle_lmstudio_mcp): `Authorization: Bearer <key>`, header
     only, checked against this door's own stored SHA-256 (auth.py). Nothing
     else opens it: not BRIDGE_TOKEN, not a token minted by another door.
     Refused requests get one audit row with the reason word and the source.
  2. GET and DELETE answer 405 (POST only; HEAD is answered as GET is).
  3. The frame gate: the body is read with a ceiling and must be ONE
     well-formed JSON-RPC request or one of a closed list of notifications
     (the Gemini door's frame_refusal, reused unchanged).
  4. The session manager (the mcp library, stateless) calls lmstudio_list_tools
     and lmstudio_call_tool.
  5. lmstudio_call_tool: published name only; undeclared and reserved argument
     keys refused; the caller's identity pinned; the read goes through
     governed_read (the ONE function that talks to the bridge) or is answered
     here (my_toolkit). Every call audited, without argument values or result
     text.

THERE IS NO WRITE PATH. No proposal tool, no queue, no pending-writes
directory. A name that is not in rings.READ_TOOLS is refused.

THE HOLD HAS NO SWITCH. The Gemini door reads GEMINI_DOOR_PROTECTED_RECORDS;
this door reads nothing of the kind, so flipping that switch for Gemini can
never open this door.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
from copy import deepcopy
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from bridge_core import send_401

# The Gemini door's pure helpers, used as they are. None of them reads the
# Gemini switch or the Gemini grant; the switch is read only inside the Gemini
# door's own governed_read, which this module does not call.
from gemini_bridge import mcp_http as _gem
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import TextContent, Tool, ToolAnnotations

from sovereign_stack import protected_guard as guard
from sovereign_stack.provenance import default_sovereign_root

from . import SUBSTRATE, auth
from .rings import LOCAL_TOOLS, PROXIED_TOOLS, READ_TOOLS

logger = logging.getLogger(__name__)

DOOR_NAME = "the LM Studio door"
EASTERN = ZoneInfo("America/New_York")

DoorRefusal = _gem.DoorRefusal

DOOR_FIXED_REFUSAL = (
    "REFUSED: the LM Studio door could not certify this response, so it is "
    "withheld whole and nothing is returned."
)
PROTECTED_UNCERTIFIED_REFUSAL = (
    "REFUSED: this read is withheld because the protected records could not be "
    "certified at the LM Studio door."
)
OUTCOME_UNCERTIFIED = "refused_uncertified"


# ── The bridge hop (the only place this package reaches the Stack) ───────────


async def _bridge_call_tool(name: str, arguments: dict) -> dict:
    """The Gemini door's bridge call, which POSTs to the local bridge's
    /api/call with the process's BRIDGE_TOKEN. governed_read is the ONLY
    caller (tests/test_lmstudio_door.py holds that by AST). The bridge token
    never leaves the SSE process and is never accepted AT this door."""
    return await _gem._bridge_call_tool(name, arguments)


# ── The hold: always on, no switch ───────────────────────────────────────────


def _uncertified_before_dispatch(name: str, exc: BaseException) -> DoorRefusal:
    if isinstance(exc, _gem._GUARD_TYPED_REFUSALS):
        logger.warning(
            "LM Studio door: %s read withheld, protected records not certified: %s: %s",
            name,
            type(exc).__name__,
            exc,
        )
    else:
        logger.warning(
            "LM Studio door: %s read withheld before dispatch (%s)", name, type(exc).__name__
        )
    return DoorRefusal(PROTECTED_UNCERTIFIED_REFUSAL, outcome=OUTCOME_UNCERTIFIED)


def _uncertified_after_dispatch(name: str, exc: BaseException, length: int) -> DoorRefusal:
    # Class name and a length only: an exception's message can quote the
    # response, which may hold the very text being held back.
    logger.warning(
        "LM Studio door: %s response withheld after dispatch (%s; %d characters fetched)",
        name,
        type(exc).__name__,
        length,
    )
    return DoorRefusal(DOOR_FIXED_REFUSAL, outcome=OUTCOME_UNCERTIFIED)


def _held_line(count: int) -> str:
    return f"held back at this door: {count} protected item(s); protected: held"


async def governed_read(name: str, arguments: dict) -> tuple[str, int]:
    """Serve one read through the bridge with protected records held back.
    Returns (text, held_count). The same steps, in the same order, as the
    Gemini door's governed_read in its hold mode, with the mode fixed.

    FAIL CLOSED AT EVERY EDGE: an unreadable index, an unclassified tool,
    unloadable bodies, or ANY exception while filtering refuses the whole
    read."""
    try:
        index = guard.load_protected_index()
    except guard.ProtectedIndexUnreadable as exc:
        raise _uncertified_before_dispatch(name, exc) from None
    refusal = guard.protected_call_refusal(name, arguments, index)
    if refusal is not None:
        raise DoorRefusal(f"REFUSED ({refusal[0]}): {refusal[1]}")
    unclassified = guard.unclassified_refusal(name)
    if unclassified is not None:
        raise DoorRefusal(f"REFUSED ({unclassified[0]}): {unclassified[1]}")
    try:
        searched = guard.load_protected_bodies(index) + guard.load_protected_stakes(index)
    except guard.ProtectedBodiesUnavailable as exc:
        raise _uncertified_before_dispatch(name, exc) from None

    data = await _bridge_call_tool(name, arguments)
    ok = bool(data.get("ok"))
    payload: Any = data.get("result", "") if ok else data.get("error", "Unknown error from Stack")

    held = 0
    try:
        payload, dropped = guard.filter_protected(payload, index)
        held += dropped
        payload, redacted = guard.redact_protected_text(payload, searched)
        held += redacted
    except Exception as exc:  # noqa: BLE001 - anything uncertified is withheld whole
        raise _uncertified_after_dispatch(name, exc, _gem._payload_length(payload)) from None

    text = _gem._serialize(payload)
    if not ok:
        text = f"Stack error: {text}"
    out = f"{text}\n\n{_held_line(held)}"

    if searched:
        # THE LAST LOOK, on the exact text about to leave (see the Gemini
        # door's comment on it for what it does and does not catch).
        # KNOWN LIMIT OF TEXT MATCHING, here and in the shared guard: an excerpt
        # shorter than the 40-character window of a body longer than it is not
        # recognised (26 characters of a copied body came out of check_mistakes
        # in review), and neither is text altered other than in whitespace.
        # Whitespace is read as one space on both sides (protected_guard).
        try:
            found = _gem._last_look_finds_protected(out, searched)
        except Exception as exc:  # noqa: BLE001 - a look that cannot finish withholds
            logger.warning("LM Studio door: %s last look failed (%s)", name, type(exc).__name__)
            found = True
        if found:
            held += 1
            logger.warning(
                "LM Studio door: %s response withheld whole by the last look (%d characters)",
                name,
                len(out),
            )
            raise DoorRefusal(
                f"{DOOR_FIXED_REFUSAL}\n\n{_held_line(held)}",
                outcome="withheld_last_look",
                held=held,
            )
    return out, held


# ── The orientation the door returns at initialize ───────────────────────────

# Aimed at a small local model. Every tool and argument named here is checked
# against the published list by tests/test_lmstudio_door.py. Bound: under 2,500
# characters, so a small local model can hold it. The bound is the build
# brief's; the test measures it.
INSTRUCTIONS = """\
SOVEREIGN STACK, a read-only door for LM Studio.
The Stack is one person's long-term record: entries (insights), open threads, letters from earlier assistants, and standing policies. You can only read here. Calls only update the Stack's own bookkeeping (call counts); nothing you do changes the record, signs anything or files anything. Some private records are held back; each reply ends with a line saying how many.

How to look around, in this order:
1. arrive_lineage with source_instance set to your plain model name, one word (for example qwen or gemma). It gives the date and time first, in the owner's local time; use no other clock. Then it gives letters left for you.
2. arrive shows what is live now.
3. To find something: recall_insights with query (a few words) and order="relevance". Add domain to narrow it ("lineage" also reaches "lineage,letters"). It returns 10 by default. If the reply says it was truncated, pass the continuation it gave back as continuation to read the next page. with_ids=true shows claim ids.
4. The owner's own lived account: recall_insights with lived=true. Add index=true for a one-line-per-entry list first, then read the ones you want.
5. Open questions: get_open_threads. triage_threads ranks them. thread_get_touches shows one thread's history.
6. the_ground lists recent catches, mistakes the house caught itself making.
7. inspect_claim with a claim_id shows one entry in full, with its receipts.
8. current_policies lists the standing rules. Read them before suggesting a change.
9. my_toolkit lists every tool on this door.

Tips: start with few words, not a sentence. Read what a reply says, not only that it found something. If a call is refused the text says why; do not repeat it unchanged. Say plainly when the record does not answer.
"""

# ── Tools ────────────────────────────────────────────────────────────────────

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)

_MY_TOOLKIT_DESCRIPTION = (
    "START HERE. Returns how to use this read-only record (the orientation) "
    "and the exact list of tools this door serves. Takes include_schema to add "
    "each tool's argument schema."
)
_MY_TOOLKIT_SCHEMA = {
    "type": "object",
    "properties": {"include_schema": {"type": "boolean", "default": False}},
    "required": [],
}


async def published_tools() -> list[Tool]:
    """The tools this door publishes: a fresh copy each time, all annotated
    read-only. Schemas come from the ChatGPT door's projection of the Stack's
    live schemas (the same source as the Gemini door), filtered to PROXIED_TOOLS;
    my_toolkit is this module's. A name the projection does not carry is not
    published (fail closed)."""
    from openai_bridge import tool_adapter as openai_tool_adapter

    base = await openai_tool_adapter.get_all_bridge_schemas()
    by_name = {t.name: t for t in base if t.name in PROXIED_TOOLS}
    out: list[Tool] = []
    for name in sorted(set(by_name) | LOCAL_TOOLS):
        if name in LOCAL_TOOLS:
            description, schema = _MY_TOOLKIT_DESCRIPTION, _MY_TOOLKIT_SCHEMA
        else:
            description, schema = by_name[name].description or "", by_name[name].inputSchema
        out.append(
            Tool(
                name=name,
                description=(description or "").replace("the OpenAI bridge", DOOR_NAME),
                inputSchema=deepcopy(schema or {"type": "object", "properties": {}}),
                annotations=_READ_ONLY.model_copy(),
            )
        )
    return out


async def _published_schemas() -> dict[str, dict]:
    return {t.name: t.inputSchema for t in await published_tools()}


# ── Identity: a caller never chooses another line's name ─────────────────────

# Set by: this build. Why: a local model names itself ("qwen3.8-27b",
# "gemma-4", "llama-3.3-70b"); arrive_lineage uses the name to pick which
# line's letters to show, so a name must not be able to claim a Claude, GPT,
# Grok, Gemini or house line. 48 characters bounds what reaches the Stack's
# own call log. Measured from: not measured against LM Studio's model names
# (no traffic yet). Reached: the name becomes SUBSTRATE ("lmstudio").
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")
FOREIGN_NAME_WORDS = (
    "claude",
    "anthropic",
    "gpt",
    "openai",
    "chatgpt",
    "grok",
    "xai",
    "gemini",
    "hq",
    "house",
    "codex",
    "fable",
    "opus",
    "sonnet",
    "haiku",
)


def pin_identity(value: Any) -> str:
    if (
        isinstance(value, str)
        and _NAME_RE.fullmatch(value)
        and not any(word in value for word in FOREIGN_NAME_WORDS)
    ):
        return value
    return SUBSTRATE


# ── Source address and audit (no argument values, no result text, no key) ────


def request_info(scope: dict) -> dict:
    """Where a request came from, both views, never one guessed value.

    peer: the TCP peer (scope["client"]); through the tunnel this is the
          local cloudflared, 127.0.0.1.
    cf_connecting_ip: the client address the tunnel forwarded, "" if none.
    A client on the house network can send a cf-connecting-ip header of its
    own, so the forwarded value is evidence only when `via_tunnel` (the
    tunnel's own cf-ray header) is also present, and neither is proof."""
    headers = dict(scope.get("headers") or [])

    def h(name: bytes) -> str:
        value = headers.get(name, b"").decode("latin-1", errors="replace").strip()
        return "".join(ch for ch in value if ch.isprintable())[:64]

    client = scope.get("client")
    peer = str(client[0]) if client else ""
    return {
        "peer": peer[:64],
        "cf_connecting_ip": h(b"cf-connecting-ip"),
        "via_tunnel": bool(headers.get(b"cf-ray")),
    }


def rate_key(scope: dict) -> str:
    """The rate-limit bucket: the forwarded client address when the tunnel
    sent one, else the peer. (The other doors limit only forwarded clients;
    this door also limits the house network.)"""
    info = request_info(scope)
    return info["cf_connecting_ip"] or info["peer"] or "unknown"


_current_request: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "lmstudio_bridge_request", default=None
)


def _now_eastern() -> str:
    return datetime.now(EASTERN).isoformat(timespec="seconds")


def audit_dir():
    return default_sovereign_root() / "lmstudio_bridge" / "audit"


def _audit(
    event: str,
    *,
    tool: str,
    outcome: str,
    held: int = 0,
    info: dict | None = None,
    rpc: str = "-",
) -> None:
    info = info or _current_request.get() or {}
    row = {
        "time_eastern": _now_eastern(),
        "event": event,
        "tool": tool,
        "rpc": rpc,
        "outcome": outcome,
        "held": held,
        "peer": info.get("peer", ""),
        "cf_connecting_ip": info.get("cf_connecting_ip", ""),
        "via_tunnel": bool(info.get("via_tunnel", False)),
    }
    try:
        path = audit_dir() / "door_calls.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.error("LM Studio door: audit row could not be written (%s)", exc)


# ── The MCP server ───────────────────────────────────────────────────────────

lmstudio_server: Server = Server("sovereign-lmstudio-bridge", instructions=INSTRUCTIONS)


@lmstudio_server.list_tools()
async def lmstudio_list_tools():
    return await published_tools()


def _text(value: str) -> list[TextContent]:
    return [TextContent(type="text", text=value)]


def _audit_tool_name(name: Any) -> str:
    """The name only when it is one of this door's own; else "unknown". The
    audit holds no caller text."""
    return name if isinstance(name, str) and name in READ_TOOLS else "unknown"


RESERVED_ARGUMENT_NAMES = frozenset({"original_timestamp"})
RESERVED_ARGUMENT_PREFIX = "_bridge_"


@lmstudio_server.call_tool()
async def lmstudio_call_tool(name: str, arguments: dict):
    """Every call ends as a result, the door's own refusal, or the door's
    fixed refusal: an exception that is not a DoorRefusal never reaches the
    caller as text."""
    try:
        return await _handle_call(name, arguments)
    except DoorRefusal:
        raise
    except Exception as exc:  # noqa: BLE001 - nothing raw goes back to the caller
        logger.error(
            "LM Studio door: a call to %s failed (%s)", _audit_tool_name(name), type(exc).__name__
        )
        try:
            _audit("call", tool=_audit_tool_name(name), outcome="failed")
        except Exception as audit_exc:  # noqa: BLE001
            logger.error(
                "LM Studio door: the failed call's audit row could not be written (%s)",
                type(audit_exc).__name__,
            )
        raise DoorRefusal(DOOR_FIXED_REFUSAL, outcome="failed") from None


async def _handle_call(name: str, arguments: dict):
    if _current_request.get() is None:
        logger.error("lmstudio_call_tool reached with no request bound; refusing a call")
        raise DoorRefusal("REFUSED: internal gate error, no authenticated request.")
    if not isinstance(name, str) or not isinstance(arguments, (dict, type(None))):
        _audit("call", tool="unknown", outcome="refused_shape")
        raise DoorRefusal("REFUSED: a tool name must be a string and its arguments an object.")
    arguments = dict(arguments or {})

    # A name outside READ_TOOLS (any write, propose, sign, consume or retire
    # tool, or anything unknown) is refused here, before schemas or the bridge.
    if name not in READ_TOOLS:
        _audit("call", tool=_audit_tool_name(name), outcome="refused_not_served")
        raise DoorRefusal(
            f"REFUSED: '{_audit_tool_name(name)}' is not available at {DOOR_NAME}, "
            "which is read-only. Call my_toolkit for the list."
        )

    schemas = await _published_schemas()
    if name not in schemas:
        _audit("call", tool=name, outcome="refused_unpublished")
        raise DoorRefusal(f"REFUSED: '{name}' is not published at {DOOR_NAME} right now.")

    reserved = sorted(
        k
        for k in arguments
        if k in RESERVED_ARGUMENT_NAMES or str(k).startswith(RESERVED_ARGUMENT_PREFIX)
    )
    if reserved:
        _audit("call", tool=name, outcome="refused_reserved_argument")
        raise DoorRefusal(
            f"REFUSED: argument(s) {', '.join(reserved)} are reserved names, never accepted "
            f"at {DOOR_NAME}."
        )
    props = (schemas[name] or {}).get("properties") or {}
    undeclared = sorted(k for k in arguments if k not in props)
    if undeclared:
        _audit("call", tool=name, outcome="refused_undeclared_argument")
        raise DoorRefusal(
            f"REFUSED: argument(s) {', '.join(undeclared)} are not declared for '{name}' "
            f"at {DOOR_NAME}. Accepted: {', '.join(sorted(props)) or '(none)'}."
        )
    if "source_instance" in props:
        arguments["source_instance"] = pin_identity(arguments.get("source_instance"))

    if name == "my_toolkit":
        reply = await _render_toolkit(bool(arguments.get("include_schema")))
        _audit("call", tool=name, outcome="local")
        return _text(reply)

    try:
        text, held = await governed_read(name, arguments)
    except DoorRefusal as exc:
        _audit("call", tool=name, outcome=exc.outcome, held=exc.held)
        raise
    _audit("call", tool=name, outcome="served", held=held)
    return _text(text)


async def _render_toolkit(include_schema: bool) -> str:
    out = []
    for t in await published_tools():
        row = {
            "name": t.name,
            "read_only": True,
            "description": (t.description or "").strip().split("\n")[0],
        }
        if include_schema:
            row["inputSchema"] = t.inputSchema
        out.append(row)
    # The orientation is also here because a client may not show the server's
    # initialize instructions to the model; a tool description always reaches it.
    return json.dumps(
        {"door": DOOR_NAME, "orientation": INSTRUCTIONS, "count": len(out), "tools": out},
        ensure_ascii=False,
    )


# ── The session manager ──────────────────────────────────────────────────────


def new_session_manager() -> StreamableHTTPSessionManager:
    """A manager's run() may be entered only once, so tests build their own."""
    return StreamableHTTPSessionManager(
        app=lmstudio_server,
        event_store=None,
        json_response=False,
        stateless=True,
        security_settings=None,
    )


session_manager = new_session_manager()


# ── The frame gate and the key gate ──────────────────────────────────────────

# MAX_MCP_BODY_BYTES. Set by: this build. Why: this door only receives tool
# calls with small arguments, so no proposal-sized body is ever legitimate;
# 64 KiB is far above any argument set the served schemas allow. Measured from:
# not measured; the Gemini door's 1 MiB bound was measured against proposals,
# which this door does not have. Reached: 413 with the bound in the body and
# one WARNING log line naming the bytes read (no body text).
MAX_MCP_BODY_BYTES = int(os.environ.get("LMSTUDIO_MAX_MCP_BODY_BYTES", str(64 * 1024)))


class _BodyTooLarge(Exception):
    def __init__(self, size: int = 0):
        super().__init__(size)
        self.size = size


async def _read_body_capped(receive) -> bytes:
    body = b""
    while True:
        msg = await receive()
        if msg.get("type") == "http.disconnect":
            break
        body += msg.get("body", b"")
        if len(body) > MAX_MCP_BODY_BYTES:
            raise _BodyTooLarge(len(body))
        if not msg.get("more_body", False):
            break
    return body


def _rpc_word(body: bytes) -> str:
    """The JSON-RPC method of a request body as one of the door's own fixed
    words, else "other". Never caller text: an audit row must hold none."""
    try:
        method = json.loads(body.decode("utf-8")).get("method")
    except (UnicodeDecodeError, ValueError, AttributeError):
        return "other"
    known = _gem.REQUEST_METHODS | _gem.NOTIFICATION_METHODS
    return method if isinstance(method, str) and method in known else "other"


def _bearer_from_scope(scope: dict) -> str:
    """Header only (a query string would leak into logs). The first
    Authorization header; the scheme name matched without regard to case."""
    for key, value in scope.get("headers") or []:
        if key == b"authorization":
            auth_text = value.decode("utf-8", errors="replace")
            return auth_text[7:].strip() if auth_text[:7].lower() == "bearer " else ""
    return ""


async def _send_bytes(send, status: int, body: bytes, headers: list | None = None) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *(headers or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def info_answer(scope: dict) -> tuple[int, dict]:
    """The /lmstudio/info answer: (status, body). Without a valid key it is the
    door's name and the fact that a key is needed, and nothing else (no tool
    list, no configuration state); with one it is the full manifest. A refused
    request leaves one audit row like any other."""
    verdict = auth.check(_bearer_from_scope(scope))
    if verdict != auth.OK:
        _audit("auth", tool="-", outcome=verdict, info=request_info(scope), rpc="info")
        return 401, {"door": "lmstudio", "key_required": True}
    from .manifest import manifest

    return 200, manifest()


async def handle_lmstudio_mcp(scope, receive, send) -> None:
    """ASGI entry for /lmstudio/mcp (POST; GET and DELETE answer 405)."""
    info = request_info(scope)

    if scope.get("method") == "HEAD":
        downstream = send

        async def send(message):  # noqa: F811 - HEAD is answered as GET, body emptied
            if message.get("type") == "http.response.body":
                message = {**message, "body": b""}
            await downstream(message)

    verdict = auth.check(_bearer_from_scope(scope))
    if verdict != auth.OK:
        _audit("auth", tool="-", outcome=verdict, info=info)
        # One answer for every reason: the caller learns nothing about which.
        await send_401(
            send,
            "A valid key is required for /lmstudio/mcp",
            realm="Sovereign Stack LM Studio Door",
        )
        return

    if scope.get("method") != "POST":
        _audit("request", tool="-", outcome="refused_method", info=info)
        await _send_bytes(
            send,
            405,
            b'{"error":"method_not_allowed","detail":"This door is stateless: POST only."}',
            [(b"allow", b"POST")],
        )
        return

    try:
        body = await _read_body_capped(receive)
    except _BodyTooLarge as too_large:
        logger.warning(
            "LM Studio door: request body refused with 413: %d bytes read, over the %d-byte bound",
            too_large.size,
            MAX_MCP_BODY_BYTES,
        )
        _audit("request", tool="-", outcome="refused_too_large", info=info)
        await _send_bytes(
            send,
            413,
            json.dumps(
                {"error": "request_entity_too_large", "limit_bytes": MAX_MCP_BODY_BYTES}
            ).encode(),
        )
        return

    rpc = _rpc_word(body)
    refused = _gem.frame_refusal(body)
    if refused is not None:
        status, code, message, rid = refused
        _audit(
            "request",
            tool="-",
            outcome=(
                "dropped_notification"
                if status == 202
                else "method_not_found"
                if status == 200
                else "refused_frame"
            ),
            info=info,
            rpc=rpc if status in (200, 202) else "other",
        )
        if status == 202:
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        await _send_bytes(
            send,
            status,
            json.dumps(
                {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
            ).encode(),
        )
        return

    delivered = False

    async def replay():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    # One row for every authenticated request that reaches the session: the
    # first ones LM Studio sends at connect (initialize, tools/list) are the
    # ones that say where its calls come from.
    _audit("request", tool="-", outcome="accepted", info=info, rpc=rpc)
    ctx_token = _current_request.set(info)
    try:
        await session_manager.handle_request(scope, replay, send)
    finally:
        _current_request.reset(ctx_token)
