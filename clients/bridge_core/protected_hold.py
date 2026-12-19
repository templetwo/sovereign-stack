"""Hold protected records back at a door that proxies reads through the bridge.

WHY THIS EXISTS (the hardening of 2026-12-18). The OpenAI and Grok doors serve a
Ring 1 read by calling the bridge's /api/call with the house's own credential,
which is the one path the bridge does not filter. Neither door ran the shared
guard (sovereign_stack.protected_guard), so a designated record came back
whole, with its stakes, to whoever held a pass at either door. The Gemini and
LM Studio doors do run it. This module gives the two older doors the same
steps, in the same order, as those doors' `governed_read`.

THE SWITCH. Each door has one environment switch, read on every read:

    OPENAI_DOOR_PROTECTED_RECORDS      GROK_DOOR_PROTECTED_RECORDS

Set to exactly "whole-with-stakes", the door returns what it returned before
this module existed, byte for byte: no check, no filter, no added line. Unset,
empty, or any other spelling, case or spacing: HOLD. One door's switch does not
open the other.

The open position exists because an owner may rule that a door reads protected
records whole; that is a decision about the owner's own records, and no door
offers a tool or a route that changes it. In a deployment the switch is part
of the service's environment, so it changes only when the service is restarted
with a new value.

IN HOLD, every read:
  1. loads the designation list once (it serves the check before the call and
     the filter after it);
  2. refuses a call that addresses a designated record, by id or by a prefix;
  3. refuses a tool nobody has classed as structured or text-producing;
  4. loads the designated bodies and their stakes text;
  ... the door then calls the bridge ...
  5. drops designated entries from the answer, wherever they sit in it;
  6. removes designated bodies and stakes text from every string in it;
  7. writes the answer as text the way the Gemini door does (a string as it
     is, anything else as JSON), then looks once more at that exact text and
     withholds all of it if any protected text is still there;
  8. ends the text with one line saying how many items were held back.

WHY A HELD READ IS JSON TEXT. In the open position these two doors write a
result that is not a string with Python's str(), as they always have. The last
look compares against protected text as JSON writes it (and as JSON writes
that again). Python's str() of a dict writes quotes and apostrophes
differently, so a body with a quote or a line break in every forty characters,
sitting where the two passes do not read (a dictionary key), left the door
unrecognised in the first build of this module; the automated review of that
commit found it on 2026-12-18 and a test holds it. Writing a held read as JSON
makes the text that leaves the same kind of text the look was built for.

FAIL CLOSED AT EVERY EDGE: an unreadable list, an unclassified tool, bodies or
stakes that cannot be loaded, or any failure while filtering, refuses the whole
read. Steps 1 to 4 run before the bridge is called, so a refusal is never
issued for a call that already happened.

WHAT IT DOES NOT COVER, stated where the check is: the limits of text matching
are the guard's and the last look's own (an excerpt shorter than the guard's
window of a longer body, and text altered other than in whitespace or JSON
escaping, are not recognised; see gemini_bridge.mcp_http on the last look).
Proposal replies and door-local tools do not pass through here; they return
nothing from the Stack.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any

from sovereign_stack import protected_guard as guard

logger = logging.getLogger(__name__)

MODE_HELD = "held"
MODE_WHOLE = "whole-with-stakes"


@dataclass(frozen=True)
class Door:
    """One door's name in refusals and logs, and its switch."""

    label: str
    switch_env: str


OPENAI_DOOR = Door(label="the OpenAI door", switch_env="OPENAI_DOOR_PROTECTED_RECORDS")
GROK_DOOR = Door(label="the Grok door", switch_env="GROK_DOOR_PROTECTED_RECORDS")


@dataclass(frozen=True)
class Hold:
    """What steps 1 and 4 loaded, carried from before the call to after it."""

    index: Any
    searched: tuple[str, ...]


class ReadWithheld(Exception):
    """A read this door refuses or withholds. Its text is what the caller gets:
    a fixed sentence, or the guard's own refusal. Never exception text, a type
    name or a path."""


def mode(door: Door) -> str:
    """HOLD unless the door's switch is exactly the open value."""
    return MODE_WHOLE if os.environ.get(door.switch_env) == MODE_WHOLE else MODE_HELD


def held_line(count: int) -> str:
    """The last line of every held read: a count and the position, nothing
    about any record. Stated when the count is zero, so "the filter ran and
    removed nothing" cannot be mistaken for "the filter did not run"."""
    return f"held back at this door: {count} protected item(s); protected: {MODE_HELD}"


def _uncertified(door: Door) -> str:
    return (
        "REFUSED: this read is withheld because the protected records could not be "
        f"certified at {door.label}."
    )


def _withheld_whole(door: Door) -> str:
    return (
        f"REFUSED: {door.label} could not certify this response, so it is withheld "
        "whole and nothing is returned."
    )


def before_dispatch(door: Door, name: str, arguments: Any) -> Hold | None:
    """Steps 1 to 4. Returns None when the door's switch is open (the caller
    then serves the read exactly as before). Raises ReadWithheld to refuse.

    The log gets the guard's own message here (its fixed prose, which names no
    path and no whole id); the caller gets a fixed sentence.
    """
    if mode(door) != MODE_HELD:
        return None
    try:
        index = guard.load_protected_index()
    except guard.ProtectedIndexUnreadable as exc:
        logger.warning(
            "%s: %s read withheld, protected records not certified: %s: %s",
            door.label,
            name,
            type(exc).__name__,
            exc,
        )
        raise ReadWithheld(_uncertified(door)) from None
    refusal = guard.protected_call_refusal(name, arguments, index)
    if refusal is not None:
        raise ReadWithheld(f"REFUSED ({refusal[0]}): {refusal[1]}")
    unclassified = guard.unclassified_refusal(name)
    if unclassified is not None:
        raise ReadWithheld(f"REFUSED ({unclassified[0]}): {unclassified[1]}")
    try:
        searched = guard.load_protected_bodies(index) + guard.load_protected_stakes(index)
    except guard.ProtectedBodiesUnavailable as exc:
        logger.warning(
            "%s: %s read withheld, protected records not certified: %s: %s",
            door.label,
            name,
            type(exc).__name__,
            exc,
        )
        raise ReadWithheld(_uncertified(door)) from None
    return Hold(index=index, searched=searched)


def _length(payload: Any) -> int:
    """A size for the log. Never raises; never returns any of the text."""
    try:
        return len(payload) if isinstance(payload, str) else len(str(payload))
    except Exception:  # noqa: BLE001 - a length is optional
        return -1


def _serialize(payload: Any) -> str:
    """The text of a held read: a string stays the string it is, anything else
    is JSON, written as the Gemini door writes it. The last look below is
    built for exactly this text (see the module docstring)."""
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False)


def _last_look_finds_protected(text: str, searched: tuple[str, ...]) -> bool:
    """The Gemini door's last look, used as it is so there is one
    implementation of it. Imported at call time: this package is the base the
    doors are built on and does not import a door at load."""
    from gemini_bridge.mcp_http import _last_look_finds_protected as last_look

    return last_look(text, searched)


def after_dispatch(door: Door, name: str, hold: Hold, ok: bool, payload: Any) -> str:
    """Steps 5 to 8, on what the bridge answered. Returns the text to send.
    Raises ReadWithheld when the answer cannot be certified.

    `payload` is the bridge's `result` when `ok`, else its `error`.

    The log gets a class name and a length here, never an exception's message:
    a message can quote the response, which may hold the text being held back.
    """
    held = 0
    try:
        payload, dropped = guard.filter_protected(payload, hold.index)
        held += dropped
        payload, redacted = guard.redact_protected_text(payload, hold.searched)
        held += redacted
        text = _serialize(payload)
    except Exception as exc:  # noqa: BLE001 - anything uncertified is withheld whole
        logger.warning(
            "%s: %s response withheld after dispatch (%s; %d characters fetched)",
            door.label,
            name,
            type(exc).__name__,
            _length(payload),
        )
        raise ReadWithheld(_withheld_whole(door)) from None
    if not ok:
        text = f"Stack error: {text}"
    out = f"{text}\n\n{held_line(held)}"

    if hold.searched:
        try:
            found = _last_look_finds_protected(out, hold.searched)
        except Exception as exc:  # noqa: BLE001 - a look that cannot finish withholds
            logger.warning("%s: %s last look failed (%s)", door.label, name, type(exc).__name__)
            found = True
        if found:
            logger.warning(
                "%s: %s response withheld whole by the last look (%d characters)",
                door.label,
                name,
                len(out),
            )
            raise ReadWithheld(f"{_withheld_whole(door)}\n\n{held_line(held + 1)}")
    return out
