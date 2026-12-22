"""
The /gemini/mcp door: MCP Streamable HTTP, stateless, ringed, protected
records held back by default.

THE ORDER EVERY REQUEST GOES THROUGH
  1. The door gate (handle_gemini_mcp): an audience-bound bearer minted by
     THIS door's OAuth (oauth.load_valid_access), header only. Nothing else
     opens it: not BRIDGE_TOKEN, not a token minted by another door.
  2. GET and DELETE answer 405 (Google: "returning HTTP 405 Method Not Allowed
     is explicitly supported" for a stateless server).
  3. The frame gate: the POST body is read with a ceiling and must be ONE
     well-formed JSON-RPC 2.0 request or one of a closed list of
     notifications. Batches, wrong versions, null ids, responses, non-object
     params and unknown top-level keys are refused here (HTTP 400) and never
     reach the session manager. A well-formed request for a method the door
     does not serve gets JSON-RPC -32601 "Method not found" at HTTP 200, and a
     well-formed notification the door does not pass on gets 202 and is
     dropped; both are answered here too (round 1 of the review, F8).
  4. The session manager (the mcp library, stateless) parses again and calls
     gemini_list_tools / gemini_call_tool.
  5. gemini_call_tool: published name only; undeclared argument keys refused;
     the caller's identity pinned; Ring 1 -> governed_read (the ONE function
     that talks to the bridge), Ring 2 -> a proposal in this door's own queue,
     door-local tools answered here. Every call audited without argument
     values or result text.

THE PROTECTED SWITCH (a build ruling of 2026-12-07)
  GEMINI_DOOR_PROTECTED_RECORDS, read from the process environment on every
  read. Exactly "as-chatgpt-door" turns the hold OFF (a designated record then
  comes back as it does through the ChatGPT door: whole, with its stakes).
  Unset, empty, any other spelling or case: HOLD. In production it changes
  only with a plist edit and a restart, which is the owner's gate. The
  identity pin applies in BOTH positions; the switch changes only what is
  held back.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import urllib.parse
from copy import deepcopy
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from bridge_core import (
    AuditEvent,
    append_audit_event,
    get_context,
    intercept,
    list_pending_writes,
    pop_bridge_metadata,
    send_401,
)
from bridge_core.interceptor import verify_proposal
from bridge_core.retired import retired_name_answer
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import TextContent, Tool, ToolAnnotations

from sovereign_stack import protected_guard as guard
from sovereign_stack.owner import read_owner
from sovereign_stack.runway import static_guide_text

from . import SUBSTRATE, oauth
from .rings import DOOR_LOCAL_TOOLS, RING_1_TOOLS, RING_2_TOOLS

logger = logging.getLogger(__name__)

DOOR_NAME = "the Gemini door"
EASTERN = ZoneInfo("America/New_York")

# ── The protected switch ─────────────────────────────────────────────────────

PROTECTED_SWITCH_ENV = "GEMINI_DOOR_PROTECTED_RECORDS"
PROTECTED_SWITCH_OPEN_VALUE = "as-chatgpt-door"
MODE_HELD = "held"
MODE_AS_CHATGPT = "as-chatgpt-door"


def protected_mode() -> str:
    """MODE_AS_CHATGPT only for the exact value; everything else holds."""
    if os.environ.get(PROTECTED_SWITCH_ENV) == PROTECTED_SWITCH_OPEN_VALUE:
        return MODE_AS_CHATGPT
    return MODE_HELD


def _mode_words(mode: str) -> str:
    return "held" if mode == MODE_HELD else "as ChatGPT's door"


# ── The bridge (where Ring 1 reads are executed) ─────────────────────────────


# Read at call time, not import, so a test or a restart with a new value is
# honoured. The master token is the same one the ChatGPT and Grok doors use
# for /api/call; it is never accepted AT this door (handle_gemini_mcp).
def _bridge_url() -> str:
    return os.environ.get("SOVEREIGN_BRIDGE_URL", "http://127.0.0.1:8100")


# BRIDGE_CALL_TIMEOUT_SECONDS. Set by: copied from the ChatGPT door's
# call_ring1_tool (openai_bridge/tool_adapter.py). Why: a boot read such as
# where_did_i_leave_off can take seconds on a large chronicle; thirty bounds a
# wedged bridge. Measured from: not measured for this door. Reached: the read
# answers "Bridge proxy error" (an httpx timeout), logged at ERROR, and nothing
# is returned from the Stack.
BRIDGE_CALL_TIMEOUT_SECONDS = 30.0


async def _bridge_call_tool(name: str, arguments: dict) -> dict:
    """POST one tool call to the bridge's /api/call with the master token and
    return its JSON envelope ({ok, result} or {ok: false, error}). The ONLY
    function in this package that reaches the Stack; governed_read is its only
    caller (tests/test_gemini_door_writes.py holds that by AST)."""
    token = os.environ.get("BRIDGE_TOKEN", "")
    if not token:
        return {"ok": False, "error": "this door has no bridge token configured"}
    try:
        async with httpx.AsyncClient(timeout=BRIDGE_CALL_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                f"{_bridge_url()}/api/call",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"tool": name, "arguments": arguments},
            )
    except httpx.HTTPError as exc:
        logger.error("Gemini door: bridge call for %s failed: %s", name, type(exc).__name__)
        return {"ok": False, "error": f"Bridge proxy error: {type(exc).__name__}"}
    if resp.status_code // 100 != 2:
        return {"ok": False, "error": f"the bridge answered HTTP {resp.status_code}"}
    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "error": "the bridge answered with a body that is not JSON"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "the bridge answered with a body that is not an object"}
    return data


class DoorRefusal(Exception):
    """A call this door refuses. The MCP server turns it into an isError result
    whose text is the message.

    `outcome` and `held` are what the door's audit row records for the
    refusal; a plain refusal of a read is "refused_protected" with nothing
    held."""

    def __init__(self, message: str, *, outcome: str = "refused_protected", held: int = 0):
        super().__init__(message)
        self.outcome = outcome
        self.held = held


# The door's fixed refusal (round 1 of the review, 2026-12-07). Used when a
# response is withheld whole by the last look (F1), when filtering fails, and
# when anything that is not the door's own refusal goes wrong while a call is
# handled (F3). It never carries exception text, a type name, or a path: what
# went wrong is in the server log and the audit row, not in the caller's reply.
DOOR_FIXED_REFUSAL = (
    "REFUSED: the Gemini door could not certify this response, so it is withheld "
    "whole and nothing is returned."
)


# A build ruling after round 1 (2026-12-07): when the guard cannot certify a
# read (the protected list unreadable, a designated record or stakes archive
# unresolved or unreadable, a bound reached, any failure while filtering), the
# caller gets THIS fixed sentence: no path, no id, no exception text. The
# detail goes to the server log only (one line: class and message), and the
# audit row gets the fixed outcome word OUTCOME_UNCERTIFIED.
PROTECTED_UNCERTIFIED_REFUSAL = (
    "REFUSED: this read is withheld because the protected records could not be "
    "certified at the Gemini door."
)
OUTCOME_UNCERTIFIED = "refused_uncertified"


# Two helpers, so the choice of what reaches the SERVER LOG is visible at each
# call site (a correction to that ruling, 2026-12-07):
#   * BEFORE dispatch, only for the guard's own typed refusals
#     (ProtectedIndexUnreadable, ProtectedBodiesUnavailable), whose messages
#     are the guard's fixed prose: the log line carries class AND message.
#   * AFTER dispatch (filtering, redacting, serializing the fetched response,
#     or the last look): the log line carries the tool name, the exception's
#     CLASS NAME and a length, never the exception's message, never repr(exc),
#     never any part of the payload, because an arbitrary exception's message
#     can quote the response, which may hold the very text being held back.
#   Any other exception before dispatch reaches the F3 wrapper in
#   gemini_call_tool, which logs its class name only.
# The caller's text is a fixed sentence and the audit outcome a fixed word in
# every case.
_GUARD_TYPED_REFUSALS = (guard.ProtectedIndexUnreadable, guard.ProtectedBodiesUnavailable)


def _uncertified_before_dispatch(name: str, exc: BaseException) -> DoorRefusal:
    """For the guard's typed refusals only: log class and message, refuse."""
    if not isinstance(exc, _GUARD_TYPED_REFUSALS):
        # Not the guard's own prose: class name only.
        logger.warning(
            "Gemini door: %s read withheld before dispatch (%s)", name, type(exc).__name__
        )
    else:
        logger.warning(
            "Gemini door: %s read withheld, protected records not certified: %s: %s",
            name,
            type(exc).__name__,
            exc,
        )
    return DoorRefusal(PROTECTED_UNCERTIFIED_REFUSAL, outcome=OUTCOME_UNCERTIFIED)


def _uncertified_after_dispatch(name: str, exc: BaseException, length: int) -> DoorRefusal:
    """For anything raised once the response is fetched: class name and a
    length in the log, never the message; the door's fixed refusal."""
    logger.warning(
        "Gemini door: %s response withheld after dispatch (%s; %d characters fetched)",
        name,
        type(exc).__name__,
        length,
    )
    return DoorRefusal(DOOR_FIXED_REFUSAL, outcome=OUTCOME_UNCERTIFIED)


def _payload_length(payload: Any) -> int:
    """A size for the log: characters of a string payload, else of its JSON
    form, else -1. Never raises; never returns any of the text."""
    try:
        return len(payload) if isinstance(payload, str) else len(json.dumps(payload, default=str))
    except Exception:  # noqa: BLE001 - a length is optional
        return -1


def _held_line(count: int, mode: str) -> str:
    """The line on every read. A count and the mode only: no index words, no
    date, nothing about any record (a build ruling of 2026-12-07)."""
    return f"held back at this door: {count} protected item(s); protected: {_mode_words(mode)}"


def _serialize(result: Any) -> str:
    """JSON text, as Google asks (structuredContent is not supported there);
    a string result stays the string it is."""
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False)


async def governed_read(name: str, arguments: dict) -> tuple[str, int]:
    """Serve one Ring 1 read through the bridge, holding protected records back
    unless the switch is exactly MODE_AS_CHATGPT. Returns (text, held_count).

    FAIL CLOSED AT EVERY EDGE, as the seat path does: an
    unreadable index, an unclassified tool, unloadable bodies, or ANY exception
    while filtering refuses the whole read. A forgotten branch withholds."""
    mode = protected_mode()
    index = None
    searched: tuple[str, ...] = ()
    if mode == MODE_HELD:
        try:
            index = guard.load_protected_index()
        except guard.ProtectedIndexUnreadable as exc:
            raise _uncertified_before_dispatch(name, exc) from None
        refusal = guard.protected_call_refusal(name, arguments, index)
        if refusal is not None:
            raise DoorRefusal(f"REFUSED ({refusal[0]}): {refusal[1]}")
        # The class table decides only whether a tool may be served at all: an
        # unclassified tool is refused. At THIS door every dispatched read gets
        # the text pass, whatever its class (a build ruling of 2026-12-07), with
        # the designated bodies AND their stakes text.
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
    if mode == MODE_HELD:
        try:
            payload, dropped = guard.filter_protected(payload, index)
            held += dropped
            payload, redacted = guard.redact_protected_text(payload, searched)
            held += redacted
        except Exception as exc:  # noqa: BLE001 - anything uncertified is withheld whole
            raise _uncertified_after_dispatch(name, exc, _payload_length(payload)) from None

    text = _serialize(payload)
    if not ok:
        text = f"Stack error: {text}"
    out = f"{text}\n\n{_held_line(held, mode)}"

    if mode == MODE_HELD and searched:
        # THE LAST LOOK, on the exact text that is about to leave (success and
        # error alike). It never rewrites; it lets the text go or withholds it.
        try:
            found = _last_look_finds_protected(out, searched)
        except Exception as exc:  # noqa: BLE001 - a look that cannot finish withholds
            logger.warning("Gemini door: %s last look failed (%s)", name, type(exc).__name__)
            found = True
        if found:
            held += 1
            logger.warning(
                "Gemini door: %s response withheld whole by the last look (%d characters)",
                name,
                len(out),
            )
            raise DoorRefusal(
                f"{DOOR_FIXED_REFUSAL}\n\n{_held_line(held, mode)}",
                outcome="withheld_last_look",
                held=held,
            )
    return out, held


# ── The last look (round 1 of the review, F1) ────────────────────────────────
#
# WHY. The structural pass walks dict VALUES and the text pass compares raw
# text inside each string. Reader A (2026-12-07, item 40) showed two shapes
# that pass both: a protected body used as a dictionary KEY, and a record
# inside a JSON string whose non-ASCII characters are \u-escaped (a body with
# an accent every few letters then has no raw window of the guard's length).
# Rather than teach the two passes every shape, the door looks once more at
# the serialized text that is about to leave, and withholds ALL of it if any
# protected body or stakes text is in it, in any of these forms:
#   as it is; as json.dumps writes it with ASCII escaping; as json.dumps
#   writes it without; and each of those once more escaped (a JSON string
#   inside a JSON string, which is what the door's own serialization makes of
#   an escaped string in a payload), with both escapings.
# Each form is built from the text as it is, from its casefold and from its
# upper case (an upper-cased accented copy escapes to different \u digits
# than a folded one), and compared case-folded against the case-folded
# response. The matching is the guard's own: whole-form containment plus any
# PROTECTED_BODY_GRAM-character window (guard._redact_string over guard._grams),
# with only its count read.
#
# WHAT THIS DOES NOT CATCH, stated where the check is:
#   * a fragment shorter than the window (PROTECTED_BODY_GRAM, 40 characters)
#     of a body longer than the window, wherever a renderer truncates a copy;
#   * text altered in other ways: HTML or XML entity escapes (&nbsp;, &#233;),
#     URL percent-encoding, base64 or any other encoding, Unicode
#     normalization changes (a decomposed NFD accent against a composed NFC
#     body), changed whitespace or punctuation, translation or paraphrase, and
#     a case change of an escaped copy that is neither all upper nor folded;
#   * anything in the door's local tools or proposal replies, which do not
#     pass through governed_read.
# It runs only in hold mode, and only when something is designated.
#
# SHORT TEXTS: the text pass matches 40-character windows of each designated
# text, so a text shorter than a window can only be matched whole. Check the
# lengths of designated texts whenever one is designated. What a shorter text
# would do, by the guard's own minimum-length rule: a field under
# PROTECTED_BODY_MIN_LENGTH (8) characters is not searched at all; a record
# with no field of 8 or more, or a stakes text under 8, makes
# load_protected_bodies / load_protected_stakes refuse, so EVERY read at this
# door is refused until it is fixed; from 8 to 39 characters the text has no window, so only the whole
# text is matched (a fragment of it passes), and because this look withholds
# the whole response on any hit, a short text that also occurs in ordinary
# prose would withhold every ordinary read that contains it.


def _escape_once(text: str) -> tuple[str, str]:
    """The inside of a JSON string literal, with and without ASCII escaping."""
    return json.dumps(text)[1:-1], json.dumps(text, ensure_ascii=False)[1:-1]


def _last_look_forms(searched: tuple[str, ...]) -> tuple[str, ...]:
    forms: set[str] = set()
    for original in searched:
        for variant in {original, original.casefold(), original.upper()}:
            level1 = {variant, *_escape_once(variant)}
            level2 = {e for form in level1 for e in _escape_once(form)}
            forms |= level1 | level2
    folded = {f.casefold() for f in forms}
    return tuple(
        sorted(
            (f for f in folded if len(f) >= guard.PROTECTED_BODY_MIN_LENGTH), key=len, reverse=True
        )
    )


def _last_look_finds_protected(text: str, searched: tuple[str, ...]) -> bool:
    """True when any form of any protected body or stakes text is in `text`,
    by the guard's own matching, case folded on both sides. Reads only."""
    forms = _last_look_forms(searched)
    if not forms:
        return False
    long_forms = [f for f in forms if len(f) >= guard.PROTECTED_BODY_GRAM]
    grams: frozenset[str] = (
        frozenset().union(*(guard._grams(f) for f in long_forms)) if long_forms else frozenset()
    )
    _unused, hits = guard._redact_string(text.casefold(), forms, grams)
    return hits > 0


# ── Annotations (truthful, a build ruling of 2026-12-07) ───────────────────────
# readOnlyHint true ONLY where a call was measured to write nothing beyond the
# three bookkeeping files every Stack read writes (calls/calls.jsonl,
# nape/observations.jsonl, spiral_state.json with no session change). Measured
# in tests/test_gemini_door_reads.py (the annotation-truth test), which fails
# if a tool marked read-only writes anything else. A tool with any other write
# is readOnlyHint false, destructiveHint false. Every tool is openWorldHint
# false: it touches this house's record and nothing outside it.
_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
_READ_THAT_WRITES = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)
_PROPOSAL = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)

# Reads measured to write something beyond the bookkeeping files, with what.
READS_THAT_WRITE: dict[str, str] = {
    "where_did_i_leave_off": "signs handoffs for its reader (handoffs/signatures.jsonl) and writes the scribe resident state",
    "heartbeat": "its first call writes the signal ledger (signals/)",
    "prior_for_turn": "appends to the priors log (reflexive/priors_log.jsonl)",
    "self_model": "action=update files a proposal in this door's queue",
}

ANNOTATIONS: dict[str, ToolAnnotations] = {}
for _name in RING_1_TOOLS:
    ANNOTATIONS[_name] = _READ_THAT_WRITES if _name in READS_THAT_WRITE else _READ_ONLY
for _name in RING_2_TOOLS:
    if _name == "self_model":
        continue  # direction-sensitive; classed with the reads that write above
    ANNOTATIONS[_name] = _PROPOSAL


# ── The published list ───────────────────────────────────────────────────────

_LOCAL_SCHEMAS: dict[str, tuple[str, dict]] = {
    "my_toolkit": (
        "Show the exact callable surface of the Gemini door: the same tools "
        "tools/list returns here, never the Stack's native list.",
        {
            "type": "object",
            "properties": {"include_schema": {"type": "boolean", "default": False}},
            "required": [],
        },
    ),
    "verify_proposal": (
        "[Ring 1, read-only] Check that a Ring 2 proposal you filed really is in "
        "this door's pending-writes queue. found=false means it is NOT: a narrated "
        "write is not a real write.",
        {
            "type": "object",
            "properties": {"proposal_id": {"type": "string"}},
            "required": ["proposal_id"],
        },
    ),
    "list_bridge_proposals": (
        "[Ring 1, read-only] List proposals in this door's pending-writes queue "
        "(default status: pending).",
        {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": [],
        },
    ),
}

# LIST_LIMIT_DEFAULT (10) and the schema's maximum for `limit` (100, in
# _LOCAL_SCHEMAS above; there is no separate constant for it). Set by: the
# first build of this door, 2026-12-07. Why: list_bridge_proposals is a
# summary for a model's context, and Google asks that results stay small
# 10 is the default the Grok door already uses for
# the same tool (grok_bridge/mcp_filtered.py, `arguments.get("limit", 10)`), so
# the doors answer alike. Measured from: not measured on this door's queue,
# which is empty until the door is live. Reached: with no `limit` the first
# ten matching proposals in file-name order are returned and "count" says how many
# came back; a `limit` above 100 (or below 1) is refused by the mcp library's
# input validation before the handler runs ("Input validation error").
LIST_LIMIT_DEFAULT = 10

# The status values the queue itself writes (clients/bridge_core/pending_writes.py:
# "pending" at creation, then "approved", "committed", "commit_failed",
# "rejected", "needs_revision"). Round 1 of the review, F4: a caller's status
# is accepted only if it is one of these; anything else is refused before the
# queue is read, with a fixed text that does not echo the value.
QUEUE_STATUSES = (
    "pending",
    "approved",
    "committed",
    "commit_failed",
    "rejected",
    "needs_revision",
)
LIST_STATUS_REFUSAL = "REFUSED: status must be one of " + ", ".join(QUEUE_STATUSES) + "."

# Argument names refused at this door BY NAME, whatever a published schema
# declares (round 1 of the review, F5). original_timestamp would let a caller
# backdate what it files; a _bridge_ key is the bridge layer's own metadata.
RESERVED_ARGUMENT_NAMES = frozenset({"original_timestamp"})
RESERVED_ARGUMENT_PREFIX = "_bridge_"


def _describe(name: str, description: str) -> str:
    # The Ring 2 descriptions are the ChatGPT door's; one names that door.
    return (description or "").replace("the OpenAI bridge", DOOR_NAME)


async def published_tools() -> list[Tool]:
    """The tools this door publishes, each a FRESH copy carrying all four
    annotations and no outputSchema.

    Ring 1 and Ring 2 schemas come from the ChatGPT door's projection
    (openai_bridge.tool_adapter.get_all_bridge_schemas: the Stack's live
    schemas for the allowlisted names), filtered to this door's rings; the
    three door-local tools are this module's. A name with no annotation row is
    NOT published (fail closed): a tool without annotations is treated by
    Google as destructive and open-world."""
    from openai_bridge import tool_adapter as openai_tool_adapter

    base = await openai_tool_adapter.get_all_bridge_schemas()
    by_name: dict[str, Tool] = {}
    for tool in base:
        if tool.name in DOOR_LOCAL_TOOLS:
            continue
        if tool.name not in RING_1_TOOLS and tool.name not in RING_2_TOOLS:
            continue
        by_name[tool.name] = tool
    out: list[Tool] = []
    for name in sorted(set(by_name) | set(_LOCAL_SCHEMAS)):
        ann = ANNOTATIONS.get(name)
        if ann is None:
            logger.warning("Gemini door: %s has no annotation row and is not published", name)
            continue
        if name in _LOCAL_SCHEMAS:
            description, schema = _LOCAL_SCHEMAS[name]
        else:
            description, schema = by_name[name].description or "", by_name[name].inputSchema
        out.append(
            Tool(
                name=name,
                description=_describe(name, description),
                inputSchema=deepcopy(schema or {"type": "object", "properties": {}}),
                annotations=ann.model_copy(),
            )
        )
    return out


async def _published_schemas() -> dict[str, dict]:
    return {t.name: t.inputSchema for t in await published_tools()}


# ── Identity ─────────────────────────────────────────────────────────────────
# The caller never chooses whose name a call carries: a
# value of the door's own family is kept, anything else (a Claude line, a
# blank, another substrate) becomes the substrate name.
#
# _GEMINI_NAME_RE. Set by: a build ruling of 2026-12-07. Why: a kept
# name must read as a Gemini model's name ("gemini", then up to four parts
# such as "-3-pro" or "-2.5-flash"); four parts of up to 32 characters fit the
# model-id shapes the builders know, and bound what a caller can write into
# the queue and the handoff ledger to about 140 characters. Measured from:
# NOT measured against a full list of Google's model ids (Google's documentation lists
# none); the examples above are from the builders' own knowledge, and there
# has been no traffic at this door to measure. Reached: a longer or differently shaped name is not kept; the
# call carries the door's own name (SUBSTRATE) instead. fullmatch, not match
# with "$", which would keep a trailing newline (round 1 of the review).
_GEMINI_NAME_RE = re.compile(r"gemini(-[a-z0-9.]{1,32}){0,4}")

# A kept name may not carry another line's or seat's word anywhere in it
# (round 1 of the review, F2: "gemini-claude-opus-5-5" and "gemini-hq" were
# kept). Matched as a substring, not only as a whole part, so "gemini-claude4"
# and "gemini-gpt4o" are caught too; none of these words occurs in a Gemini
# model id. A name that carries one becomes the door's own name.
FOREIGN_NAME_WORDS = (
    "claude",
    "anthropic",
    "gpt",
    "openai",
    "chatgpt",
    "grok",
    "xai",
    "hq",
    "house",
    "codex",
)


def pin_identity(value: Any) -> str:
    if (
        isinstance(value, str)
        and _GEMINI_NAME_RE.fullmatch(value)
        and not any(word in value for word in FOREIGN_NAME_WORDS)
    ):
        return value
    return SUBSTRATE


# ── Audit (no argument values, no result text) ───────────────────────────────


def _now_eastern() -> str:
    return datetime.now(EASTERN).isoformat(timespec="seconds")


def _audit_dir():
    return get_context(SUBSTRATE).audit_dir


def _audit(event: str, *, tool: str, ring: int | None, outcome: str, held: int = 0) -> None:
    grant = _current_grant.get() or {}
    row = {
        "time_eastern": _now_eastern(),
        "event": event,
        "tool": tool,
        "ring": ring,
        "outcome": outcome,
        "held": held,
        "family": str(grant.get("family_id", ""))[:12],
        "mode": protected_mode(),
    }
    try:
        path = _audit_dir() / "door_calls.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.error("Gemini door: audit row could not be written (%s)", exc)


def audit_owner_revoke(family_id: str) -> None:
    """One row per token family the owner's command ended (gemini_bridge.cli,
    the Gemini door tidy-up): event `owner_revoke`, outcome `revoked`, the same fields as
    every other row, `family` cut to 12 characters as always. Written from the
    owner's shell, so `mode` is the protected mode of THAT shell's environment,
    not the server's."""
    ctx_token = _current_grant.set({"family_id": family_id})
    try:
        _audit("owner_revoke", tool="-", ring=None, outcome="revoked")
    finally:
        _current_grant.reset(ctx_token)


def _first_ring2_for_family() -> None:
    """One audit row on the first Ring 2 call per token family (a build ruling of
    2026-12-07, in place of a connect-time probe, which a stateless door has
    no connection to hang on). A marker per family, created exclusively."""
    grant = _current_grant.get() or {}
    family = str(grant.get("family_id", "")) or "unknown"
    digest = hashlib.sha256(family.encode()).hexdigest()[:32]
    marker = _audit_dir() / "ring2_families" / digest
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.open("x"):
            pass
    except FileExistsError:
        return
    except OSError as exc:
        logger.error("Gemini door: first-ring-2 marker could not be written (%s)", exc)
        return
    _audit("first_ring2_call", tool="-", ring=2, outcome="seen")


# ── The MCP server ───────────────────────────────────────────────────────────

_current_grant: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "gemini_bridge_grant", default=None
)

_DOOR_NOTE = (
    "This is the Gemini door of the Sovereign Stack. Reads come from the house's "
    "record. Every write you make becomes a PROPOSAL in this door's queue and "
    "lands only when the owner approves it; check one with verify_proposal. "
    "Some records are held back at this door; each read ends with a line "
    "saying how many items were held back. The tool list is fixed when you "
    "connect; use Sync schema in the Gemini app to refresh it.\n\n"
)

gemini_server: Server = Server(
    "sovereign-gemini-bridge", instructions=_DOOR_NOTE + static_guide_text()
)


@gemini_server.list_tools()
async def gemini_list_tools():
    return await published_tools()


def _text(value: str) -> list[TextContent]:
    return [TextContent(type="text", text=value)]


_KNOWN_TOOL_NAMES = frozenset(RING_1_TOOLS | RING_2_TOOLS | DOOR_LOCAL_TOOLS)


def _audit_tool_name(name: Any, *, retired: bool = False) -> str:
    """The tool field of an audit row: the name only when it is one of this
    door's own tool names or a retired name; otherwise the fixed word
    "unknown". The audit holds no caller text (round 1 of the review, F10)."""
    if isinstance(name, str) and (retired or name in _KNOWN_TOOL_NAMES):
        return name
    return "unknown"


@gemini_server.call_tool()
async def gemini_call_tool(name: str, arguments: dict):
    """Every call, whatever happens in it, ends as a result, the door's own
    refusal, or the door's fixed refusal (round 1 of the review, F3): an
    exception that is not a DoorRefusal never reaches the caller as text, and
    the call still gets an audit row saying it failed."""
    try:
        return await _handle_call(name, arguments)
    except DoorRefusal:
        raise
    except Exception as exc:  # noqa: BLE001 - nothing raw goes back to the caller
        # Class name only, never the message (it can quote a fetched response);
        # the tool name only when it is the door's own word (F10).
        logger.error(
            "Gemini door: a call to %s failed (%s)", _audit_tool_name(name), type(exc).__name__
        )
        try:
            _audit("call", tool=_audit_tool_name(name), ring=None, outcome="failed")
        except Exception as audit_exc:  # noqa: BLE001 - the refusal still goes out
            logger.error(
                "Gemini door: the failed call's audit row could not be written (%s)",
                type(audit_exc).__name__,
            )
        raise DoorRefusal(DOOR_FIXED_REFUSAL, outcome="failed") from None


async def _handle_call(name: str, arguments: dict):
    if _current_grant.get() is None:
        logger.error("gemini_call_tool reached with no grant bound; refusing a call")
        raise DoorRefusal("REFUSED: internal gate error, no authenticated grant for this request.")
    if not isinstance(name, str) or not isinstance(arguments, (dict, type(None))):
        _audit("call", tool="?", ring=None, outcome="refused_shape")
        raise DoorRefusal("REFUSED: a tool name must be a string and its arguments an object.")
    arguments = dict(arguments or {})

    schemas = await _published_schemas()
    if name not in schemas:
        retired = retired_name_answer(
            name, door=DOOR_NAME, callable_here=RING_1_TOOLS | RING_2_TOOLS
        )
        _audit(
            "call",
            tool=_audit_tool_name(name, retired=retired is not None),
            ring=3,
            outcome="retired" if retired else "refused_unknown",
        )
        if retired is not None:
            return _text(retired)
        raise DoorRefusal(
            f"REFUSED: '{name}' is not available at {DOOR_NAME}. Call my_toolkit for the list."
        )

    reserved = sorted(
        k
        for k in arguments
        if k in RESERVED_ARGUMENT_NAMES or str(k).startswith(RESERVED_ARGUMENT_PREFIX)
    )
    if reserved:
        _audit("call", tool=name, ring=None, outcome="refused_reserved_argument")
        raise DoorRefusal(
            f"REFUSED: argument(s) {', '.join(reserved)} are reserved names, never accepted "
            f"at {DOOR_NAME}: treated as not declared, whatever a schema says."
        )

    props = (schemas[name] or {}).get("properties") or {}
    undeclared = sorted(k for k in arguments if k not in props)
    if undeclared:
        _audit("call", tool=name, ring=None, outcome="refused_undeclared_argument")
        raise DoorRefusal(
            f"REFUSED: argument(s) {', '.join(undeclared)} are not declared for '{name}' "
            f"at {DOOR_NAME}. Accepted: {', '.join(sorted(props)) or '(none)'}."
        )
    if "source_instance" in props:
        arguments["source_instance"] = pin_identity(arguments.get("source_instance"))

    # Door-local tools: the answer is built first and the row written after, so
    # a refusal or a failure inside one leaves exactly one row, not two.
    if name in ("my_toolkit", "verify_proposal", "list_bridge_proposals"):
        try:
            if name == "my_toolkit":
                reply = await _render_toolkit(bool(arguments.get("include_schema")))
            elif name == "verify_proposal":
                reply = _verify_proposal_text(str(arguments.get("proposal_id", "")).strip())
            else:
                reply = _list_proposals_text(arguments)
        except DoorRefusal as exc:
            _audit("call", tool=name, ring=1, outcome=exc.outcome)
            raise
        _audit("call", tool=name, ring=1, outcome="local")
        return _text(reply)

    is_read = name in RING_1_TOOLS and (
        name != "self_model" or arguments.get("action", "read") == "read"
    )
    if is_read:
        try:
            text, held = await governed_read(name, arguments)
        except DoorRefusal as exc:
            _audit("call", tool=name, ring=1, outcome=exc.outcome, held=exc.held)
            raise
        _audit("call", tool=name, ring=1, outcome="served", held=held)
        return _text(text)
    if name in RING_2_TOOLS:
        return _text(_propose(name, arguments))
    # Unreachable while the published list is built from the rings; kept so a
    # future list change cannot route a name anywhere by falling through.
    _audit("call", tool=name, ring=3, outcome="refused_unrouted")
    raise DoorRefusal(f"REFUSED: '{name}' has no route at {DOOR_NAME}.")


def _propose(name: str, arguments: dict) -> str:
    """Ring 2: a proposal in this door's own queue, nothing else."""
    meta = pop_bridge_metadata(arguments, substrate=SUBSTRATE)
    meta["source_instance"] = pin_identity(meta.get("source_instance"))
    ctx = get_context(SUBSTRATE)
    result = intercept(
        ctx,
        tool_name=name,
        args=arguments,
        source_instance=meta["source_instance"],
        session_id=meta["session_id"],
        compass_check_result=meta["compass_check_result"],
        compass_check_rationale=meta["compass_check_rationale"],
    )
    append_audit_event(
        ctx,
        AuditEvent.PROPOSAL_CREATED if result.allowed else AuditEvent.VALIDATION_FAILED,
        proposal_id=result.proposal.proposal_id if result.proposal else "none",
        actor=meta["source_instance"],
        details={"tool": name, "ring": result.ring, "error": result.error},
    )
    _first_ring2_for_family()
    if not result.allowed:
        _audit("call", tool=name, ring=result.ring, outcome="proposal_rejected")
        raise DoorRefusal(f"PROPOSAL REJECTED during validation.\nReason: {result.error}")
    p = result.proposal
    reply = (
        "PROPOSAL CREATED: not committed.\n"
        f"proposal_id: {p.proposal_id}\n"
        f"tool: {p.tool}\n"
        f"commit_target: {p.commit_target}\n"
        f"risk: {p.risk_level}\n"
        f"status: {p.status}\n"
        f"source_instance: {p.source_instance}\n\n"
        f"It needs {read_owner().whose()} approval before anything is written. "
        "Check it with verify_proposal."
    )
    # The row after the reply is built, so a failure while building it leaves
    # one "failed" row (F3), not a "created" row followed by a "failed" one.
    _audit("call", tool=name, ring=2, outcome="proposal_created")
    return reply


def _verify_proposal_text(proposal_id: str) -> str:
    if not proposal_id:
        raise DoorRefusal("verify_proposal: proposal_id is required.", outcome="refused_shape")
    vr = verify_proposal(get_context(SUBSTRATE), proposal_id)
    if vr.get("found"):
        return json.dumps(
            {
                "found": True,
                "proposal_id": vr.get("proposal_id"),
                "tool": vr.get("tool"),
                "status": vr.get("status"),
                "substrate": vr.get("substrate"),
                "risk_level": vr.get("risk_level"),
                "timestamp": vr.get("timestamp"),
                "chain_valid": vr.get("chain_valid"),
            },
            ensure_ascii=False,
        )
    return json.dumps(
        {
            "found": False,
            "proposal_id": proposal_id,
            "note": "No such proposal is in this door's queue: the write was NOT filed.",
        }
    )


def _list_proposals_text(arguments: dict) -> str:
    status = arguments.get("status")
    if status is None or status == "":
        status = "pending"
    if not isinstance(status, str) or status not in QUEUE_STATUSES:
        raise DoorRefusal(LIST_STATUS_REFUSAL, outcome="refused_status")
    limit = arguments.get("limit") or LIST_LIMIT_DEFAULT
    rows = list_pending_writes(get_context(SUBSTRATE), status=status)[: int(limit)]
    return json.dumps(
        {
            "status": status,
            "count": len(rows),
            "proposals": [
                {
                    "proposal_id": r.get("proposal_id"),
                    "tool": r.get("tool"),
                    "risk_level": r.get("risk_level"),
                    "timestamp": r.get("timestamp"),
                    "source_instance": r.get("source_instance"),
                    "status": r.get("status"),
                }
                for r in rows
            ],
        },
        ensure_ascii=False,
    )


async def _render_toolkit(include_schema: bool) -> str:
    tools = await published_tools()
    out = []
    for t in tools:
        ann = t.annotations
        row = {
            "name": t.name,
            "ring": 2 if t.name in RING_2_TOOLS and t.name != "self_model" else 1,
            "read_only": bool(ann and ann.readOnlyHint),
            "description": (t.description or "").strip().split("\n")[0],
        }
        if include_schema:
            row["inputSchema"] = t.inputSchema
        out.append(row)
    return json.dumps({"door": DOOR_NAME, "count": len(out), "tools": out}, ensure_ascii=False)


# ── The session manager ──────────────────────────────────────────────────────


def new_session_manager() -> StreamableHTTPSessionManager:
    """A manager's run() may be entered only once, so tests build their own.
    security_settings=None, as on the Claude door (behind the tunnel)."""
    return StreamableHTTPSessionManager(
        app=gemini_server,
        event_store=None,
        json_response=False,
        stateless=True,
        security_settings=None,
    )


session_manager = new_session_manager()


# ── The frame gate ───────────────────────────────────────────────────────────

# MAX_MCP_BODY_BYTES. Set by: the first build of this door, 2026-12-07; basis
# measured the same day. Why: the route is public and the mcp library
# reads a POST body whole with no ceiling; the largest legitimate frame is a
# proposal. Measured from: the proposals already filed at the two older
# doors, the largest about 12 KB, so 1 MiB is about 85 times the largest ever
# filed. Reached: 413 with the bound in the body, and
# one WARNING log line naming the bytes read when the bound was passed and the
# bound (no body text); the session manager never sees the frame.
MAX_MCP_BODY_BYTES = int(os.environ.get("GEMINI_MAX_MCP_BODY_BYTES", str(1024 * 1024)))

REQUEST_METHODS = frozenset({"initialize", "ping", "tools/list", "tools/call"})
NOTIFICATION_METHODS = frozenset({"notifications/initialized", "notifications/cancelled"})
_FRAME_KEYS = frozenset({"jsonrpc", "id", "method", "params"})


# What the door answers ITSELF (round 1 of the review, F8). A MALFORMED frame
# is refused with HTTP 400. A WELL-FORMED request (jsonrpc "2.0", a string or
# integer id, a string method, params absent or an object, no other members)
# whose method is not in REQUEST_METHODS is answered here with HTTP 200 and the
# JSON-RPC error -32601 "Method not found" under the same id, as any MCP server
# answers a method it does not offer (prompts/list, resources/list,
# logging/setLevel ...), so a client probing them does not take the door for a
# broken server. A WELL-FORMED notification (no id) whose method begins
# "notifications/" and is not in NOTIFICATION_METHODS is answered 202 and
# dropped. Neither ever reaches the session manager or the tool dispatcher.
METHOD_NOT_FOUND = (200, -32601, "Method not found")


def frame_refusal(body: bytes) -> tuple[int, int, str, Any] | None:
    """(http_status, jsonrpc_code, message, id) for a frame this door refuses
    or answers itself, or None for one it lets through to the session manager.

    A request (has an id) is passed on only for a method in REQUEST_METHODS; a
    well-formed request for any other method gets METHOD_NOT_FOUND (HTTP 200).
    A frame with no id is passed on only for a notification in
    NOTIFICATION_METHODS (notifications/initialized, which every client sends
    after initialize and which carries no id by the spec, and
    notifications/cancelled, a cancellation a client may send for a request in
    flight); another well-formed "notifications/..." is answered 202 here and
    dropped (http_status 202, code 0, empty message). Responses, batches and
    every other malformed frame are refused with HTTP 400."""
    try:
        obj = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, -32700, "Parse error: the body is not JSON text", None
    if isinstance(obj, list):
        return 400, -32600, "Invalid Request: batches are not accepted at this door", None
    if not isinstance(obj, dict):
        return 400, -32600, "Invalid Request: the body must be one JSON-RPC object", None
    rid = obj.get("id")
    echo = rid if isinstance(rid, (str, int)) and not isinstance(rid, bool) else None
    extra = sorted(set(obj) - _FRAME_KEYS)
    if extra:
        return 400, -32600, f"Invalid Request: unexpected member(s) {', '.join(extra)}", echo
    if obj.get("jsonrpc") != "2.0":
        return 400, -32600, 'Invalid Request: jsonrpc must be "2.0"', echo
    method = obj.get("method")
    if not isinstance(method, str):
        return (
            400,
            -32600,
            "Invalid Request: a method is required (responses are not accepted)",
            echo,
        )
    if "params" in obj and not isinstance(obj["params"], dict):
        return 400, -32602, "Invalid params: params must be an object", echo
    if "id" in obj:
        if echo is None:
            return 400, -32600, "Invalid Request: id must be a string or an integer", None
        if method not in REQUEST_METHODS:
            status, code, message = METHOD_NOT_FOUND
            return status, code, message, echo
        return None
    if method not in NOTIFICATION_METHODS:
        if method.startswith("notifications/"):
            return 202, 0, "", None
        return 400, -32600, "Invalid Request: this method needs an id or is not accepted", None
    return None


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


def _bearer_from_scope(scope: dict) -> str:
    """Header only (no ?token= form: query strings leak into logs). Only the
    first Authorization header is read. The scheme name is matched without
    regard to case (RFC 7235 section 2.1; the Gemini door tidy-up); everything else is as
    it was: "Bearer" and one space, then the pass, which load_valid_access
    still checks for the exact minted shape."""
    for key, value in scope.get("headers") or []:
        if key == b"authorization":
            auth = value.decode("utf-8", errors="replace")
            return auth[7:].strip() if auth[:7].lower() == "bearer " else ""
    return ""


def resource_metadata_url() -> str | None:
    """RFC 9728 path-insertion form, derived from the canonical resource. None
    when the door is not set up: the refusal then names no address."""
    if oauth.CANONICAL_RESOURCE is None:
        return None
    parts = urllib.parse.urlsplit(oauth.CANONICAL_RESOURCE)
    return f"{parts.scheme}://{parts.netloc}/.well-known/oauth-protected-resource{parts.path}"


async def handle_gemini_mcp(scope, receive, send) -> None:
    """ASGI entry for /gemini/mcp (POST; GET and DELETE answer 405).

    HEAD (first connection, P4: Google's first probe was a HEAD, answered 404)
    is answered exactly as GET is, 401 with the same WWW-Authenticate or 405
    with Allow, with every body emptied."""
    if scope.get("method") == "HEAD":
        downstream = send

        async def send(message):
            if message.get("type") == "http.response.body":
                message = {**message, "body": b""}
            await downstream(message)

    record = oauth.load_valid_access(_bearer_from_scope(scope))
    if record is None:
        await send_401(
            send,
            "Valid audience-bound Bearer token required for /gemini/mcp",
            realm="Sovereign Stack Gemini Door",
            resource_metadata_url=resource_metadata_url(),
        )
        return

    if scope.get("method") != "POST":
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
            "Gemini door: request body refused with 413: %d bytes read, over the %d-byte bound",
            too_large.size,
            MAX_MCP_BODY_BYTES,
        )
        await _send_bytes(
            send,
            413,
            json.dumps(
                {"error": "request_entity_too_large", "limit_bytes": MAX_MCP_BODY_BYTES}
            ).encode(),
        )
        return

    refused = frame_refusal(body)
    if refused is not None:
        status, code, message, rid = refused
        if status == 202:
            # A notification this door does not pass on: accepted and dropped.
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

    grant = {
        "family_id": record.get("family_id", ""),
        "client_id": record.get("client_id", ""),
        "scope": record.get("scope", ""),
    }
    ctx_token = _current_grant.set(grant)
    try:
        await session_manager.handle_request(scope, replay, send)
    finally:
        _current_grant.reset(ctx_token)
