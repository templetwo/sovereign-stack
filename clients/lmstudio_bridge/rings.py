"""
What the LM Studio door serves: derived from the Gemini door's Ring 1, not copied.

  served = Gemini Ring 1
           - every read the Gemini door itself measured as writing something
             beyond the three bookkeeping files (READS_THAT_WRITE: it signs
             handoffs, writes the signal ledger, appends the priors log, or
             can file a self_model update)
           - the Gemini door's own local tools (they are about its proposal
             queue; this door has none)
           + my_toolkit, answered by this door (writes nothing)

where_did_i_leave_off is left out, not forced to consume=false: besides
signing handoffs it writes the scribe's resident state (READS_THAT_WRITE says
so). arrive_lineage and arrive cover arrival.

descend is NOT served: it is in neither the Gemini ring nor the ChatGPT
projection this door takes its schemas from, so the door cannot publish it
without a new schema source, and the orientation does not name it.

Nothing below can name a write: the module refuses to import if any name in
the served set is a known write, sign, consume or retire tool.
"""

from __future__ import annotations

from gemini_bridge.mcp_http import READS_THAT_WRITE
from gemini_bridge.rings import DOOR_LOCAL_TOOLS, RING_1_TOOLS

# Answered by this door, never proxied. Reads nothing from the Stack.
LOCAL_TOOLS: frozenset[str] = frozenset({"my_toolkit"})

PROXIED_TOOLS: frozenset[str] = RING_1_TOOLS - frozenset(READS_THAT_WRITE) - DOOR_LOCAL_TOOLS
READ_TOOLS: frozenset[str] = PROXIED_TOOLS | LOCAL_TOOLS

# Names that write, sign, consume, retire or file something. A tripwire, not
# the mechanism: the mechanism is the derivation above.
KNOWN_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "record_insight",
        "record_open_thread",
        "record_learning",
        "record_catch",
        "supersede_insight",
        "handoff",
        "thread_touch",
        "resolve_thread_by_id",
        "spiral_reflect",
        "spiral_inherit",
        "close_session",
        "set_policy",
        "signal_ack",
        "nape_ack",
        "archive_exchange",
        "where_did_i_leave_off",
        "heartbeat",
        "prior_for_turn",
        "self_model",
        "verify_proposal",
        "list_bridge_proposals",
        "propose_insight",
        "propose_learning",
        "end_bridge_session",
    }
)

_bad = READ_TOOLS & KNOWN_WRITE_TOOLS
if _bad:  # pragma: no cover - an import-time tripwire
    raise ImportError(f"LM Studio door ring names a write tool: {sorted(_bad)}")
