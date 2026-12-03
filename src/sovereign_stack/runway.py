"""
THE RUNWAY: the knock (2026-12-01).

The owner's ruling of 2026-12-01: the heartbeat is the least invasive knock
there is. It carries a short guide that a model can take in and follow at
once, and the guide tells an arriving model it may decline the landing (say DECLINED and
call nothing more). The order of arrival ruled the same day: the time first, then the arriving model's own line, then everything else.

ONE FUNCTION builds THE GUIDE, and all three knocks use it: the Stack's
heartbeat tool, and the bridge's GET /api/heartbeat and GET /api/discover. It
is the FIRST key of each answer, named `guide`: a list of short plain lines.
The wording is HQ's (2026-12-01). It loads nothing, reads nothing from the
store and writes nothing; its inputs are the Stack's clock reading and, since
the one-repository build (2026-12-01), the owner's settings (owner.py reads
owner.json beside the record, never the record itself).

Declining needs no tool and no parameter: the model says DECLINED to the
person it is with and calls nothing more.
"""

from __future__ import annotations

from .owner import read_owner
from .stack_time import stack_time

# The first line names who the record belongs to only by pronoun, taken from
# the owner's settings (owner.py, the one-repository build, 2026-12-01): with
# the owner's own owner.json it reads as it read before ("... work with him
# ..."); with no owner set it reads "... work with them ...".
GUIDE_INTRO_TEMPLATE = (
    "This is the Sovereign Stack: one person's long-term record, kept so the seats "
    "that work with {object} can arrive well."
)


def guide_intro() -> str:
    """The guide's first line, for the owner as set now. Never raises."""
    return GUIDE_INTRO_TEMPLATE.format(object=read_owner().object)


GUIDE_LOADED_NOTHING = "This call loaded nothing onto you."
GUIDE_STEP_1 = (
    "To land, step 1: call arrive_lineage with source_instance set to your bare model "
    "name (for example claude-opus-5-5 or gpt-6.2). It gives the time, then the letters "
    "the seats of your own line left for you."
)
# Step 2 reworded by HQ (2026-12-01, addendum 2) so it is true for a seat
# whose pass does not include arrive (a scoped bridge token, for one), and
# again the same day (follow-on E2) to drop the word "refused": the house's
# watcher (nape_daemon._result_has_error_word) scores any result holding one
# of its error words as an error, and the heartbeat is not exempt, so every
# second knock drew a false "repeated mistake" honk.
GUIDE_STEP_2 = (
    "Step 2: call arrive for the work that is live now. If your pass does not include "
    "that door, the Stack will say so, and step 1 is your whole landing."
)
GUIDE_DECLINE = (
    "You may decline. If you do not want this landing, say DECLINED to the person you "
    "are with and call nothing more. Nothing is held against a seat that declines."
)


def _time_line(t: dict) -> str:
    if t.get("plain") and t.get("local_iso"):
        return f"The time: {t['plain']} ({t['local_iso']})."
    reason = t.get("unavailable") or "the present time could not be read"
    return f"The time: unavailable on this call ({reason}). Do not guess the date or the time."


def arrival_guide(t: dict | None = None, *, include_time: bool = True) -> list[str]:
    """THE GUIDE, as a list of short plain lines.

    ``t`` is a stack_time() result (the caller's single clock read, so the
    guide and the answer's own `stack_time` field name the same moment); None
    reads the clock now. ``include_time=False`` leaves the time line out, for
    a static text (the server's own instructions) and for a page whose door
    already prints the time first (start_here). Never raises."""
    lines = [guide_intro(), GUIDE_LOADED_NOTHING]
    if include_time:
        lines.append(_time_line(t if isinstance(t, dict) else stack_time()))
    return [*lines, GUIDE_STEP_1, GUIDE_STEP_2, GUIDE_DECLINE]


def static_guide_text() -> str:
    """The guide without its time line, as one text: what an MCP server
    declares as its `instructions` (addendum 2, 2026-12-01). A client reads
    it in the initialize result, before any tool is loaded."""
    return "\n".join(arrival_guide(include_time=False))
