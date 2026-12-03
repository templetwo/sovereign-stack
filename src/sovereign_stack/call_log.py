"""The server's log of calls: one line per tool call, by name and seat, never an argument.

WHY (the version-2 plan, "Fewer tools": fix the count itself). The call count
that decided which tools to retire was read from Nape's observation log, and
the server leaves six names out of that log on purpose
(``server._NAPE_AUTOHOOK_EXCLUDE``: Nape's own tools, ``my_toolkit`` and
``start_here``), so a count could not tell a tool nobody wants from a tool
nobody can reach. Nor did it say which seat called. This log takes EVERY call
that reaches the MCP entry (``server.handle_tool``), the excluded six, refused
calls and retired names included.

ONE LINE, FOUR FIELDS, NOTHING ELSE:
  timestamp  the moment, ISO-8601 in UTC, as the Stack's other stamps are
             written today
  tool       the tool's name when the server knows it (published or retired);
             null for a name it has never registered, because a name a caller
             made up can carry text, and this log carries none
  seat       the seat a transport established for the call (the seat socket's
             X-Sovereign-Seat, held in ``dispatch_context.CALLER_SEAT``), bare,
             or null when none did. Never the server's own spiral session,
             which names the server and not a caller, and never "unknown"
  outcome    "ok" when the tool answered, "error" when the call raised

WHAT IT NEVER WRITES: an argument, a result, an error text. The Nape log keeps
arguments and results because its drift detectors read them; this one exists
to be counted, so it keeps nothing a count does not need.

FAILURE. A write that fails must not fail the call, so ``server.handle_tool``
catches it and logs a warning naming the error. The count read from this file
is therefore a floor, and says so in its own docstring here: a missing line
means a write failed, never that a call did not happen. A pytest run aimed at
the live store is the one failure that is not swallowed
(``live_store_guard.LiveStoreWriteRefused``), so a leaking test fails by name.

NO ROTATION. The file grows by one short line per call: 99 to 125 bytes,
measured on the lines this module writes (a short tool name with no seat, a
long one with a seat). At the server's own count of 89,008 calls in 86 days
(the version-2 plan, section 6; about 1,035 a day) that is roughly 37 to 47 MB
a year, and less once the message-board poll that made up 64,988 of those
calls stops with its tools. Nothing here trims it;
trimming is a later decision, not this build's.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .live_store_guard import refuse_if_test_targets_live

CALL_LOG_DIRNAME = "calls"
CALL_LOG_FILENAME = "calls.jsonl"

OUTCOMES = frozenset({"ok", "error"})


class CallLog:
    """Append-only log of tool calls under ``<root>/calls/calls.jsonl``."""

    def __init__(self, root: str | Path) -> None:
        self.path = Path(root) / CALL_LOG_DIRNAME / CALL_LOG_FILENAME

    def record(self, *, tool: str | None, seat: str | None, outcome: str) -> dict:
        """Append one line and return it. Raises on any failure; the caller decides.

        ``tool`` must already be a registered name or None: the caller (the
        server, which knows its registry) makes that call, not this module.
        """
        if outcome not in OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(OUTCOMES)}, got {outcome!r}")
        refuse_if_test_targets_live(self.path, store="calls")
        line = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tool": tool or None,
            "seat": seat or None,
            "outcome": outcome,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(line, sort_keys=True) + "\n").encode("utf-8")
        # One write on an O_APPEND descriptor: a line this short lands whole,
        # so concurrent writers interleave by line, never inside one.
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        return line
