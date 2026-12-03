from __future__ import annotations

"""
The plain answer a ringed door gives to a call to a name the server retired.

Added by the door-matches-house build, 2026-12-01. Before it, the OpenAI and
Grok doors still PUBLISHED three tools the server retired on 2026-09-06
(comms_acknowledge, store_compaction_summary, reflection_ack), and a call to any
of them fell to the Ring-3 refusal, which said the tool was not available and
nothing about why or what to use. The doors no longer publish them; a model
that still calls one by name gets the server's own retirement text instead.

THE TEXT COMES FROM THE SERVER, IN PROCESS. ``server.RETIRED_TOOLS`` and
``server.retired_tool_error`` are the server's own table and wording, so a
door cannot carry a stale copy of either. The call is NEVER proxied to the
Stack: a retired name is not in any ring, and routing it anywhere would open a
route this answer exists only to explain.

This changes no routing. A door calls it only for a name it already refuses as
Ring 3, and it returns None for any name the server has not retired, so the
door's existing refusal still answers every other name.
"""

from collections.abc import Iterable


def retired_name_answer(name: str, *, door: str, callable_here: Iterable[str]) -> str | None:
    """The retirement text for ``name`` at ``door``, or None if it is not retired.

    ``callable_here`` is the door's own ring membership. When the server names
    a replacement this door does not offer either, the answer says so rather
    than pointing a model at a tool it will be refused.
    """
    try:
        from sovereign_stack.server import RETIRED_TOOLS, retired_tool_error
    except Exception:  # noqa: BLE001 — no server, so the door's old refusal answers
        return None
    if name not in RETIRED_TOOLS:
        return None
    text = f"RETIRED: {retired_tool_error(name)}\n'{name}' is not offered at {door}."
    replacement = RETIRED_TOOLS[name].replacement
    if replacement and replacement not in set(callable_here):
        text += f" {replacement} is not offered at {door} either."
    return text
