"""
Rings for the Gemini door.

Base scope is the canonical ring system in bridge_core.rings, the same for
every external substrate. This module only NARROWS it and adds the knock, the
direction bridge_core.rings allows a door to move.

Ring 1 = CANONICAL_RING_1 + heartbeat, minus witness_boot and spiral_inherit.
  * heartbeat: the owner's pick of the same read list as ChatGPT, whose Ring 1
    carries it (a build ruling of 2026-12-07).
  * witness_boot: no door serves it and the server has never had it.
  * spiral_inherit: it rotates and saves the house's spiral session
    (server.py), which is a state change, not a read; HQ's decision for this
    door. Whether it also leaves the ChatGPT and Grok lists is the owner's.
Ring 2 = CANONICAL_RING_2, unchanged: every write becomes a proposal.
"""

from __future__ import annotations

from bridge_core.rings import (
    CANONICAL_COMMIT_TARGETS,
    CANONICAL_RING_1,
    CANONICAL_RING_2,
)

RING_1_TOOLS: frozenset[str] = (CANONICAL_RING_1 | frozenset({"heartbeat"})) - frozenset(
    {"witness_boot", "spiral_inherit"}
)
RING_2_TOOLS: frozenset[str] = CANONICAL_RING_2
COMMIT_TARGETS: dict[str, str] = dict(CANONICAL_COMMIT_TARGETS)

# Answered by the door itself, never proxied to the Stack.
DOOR_LOCAL_TOOLS: frozenset[str] = frozenset(
    {"my_toolkit", "verify_proposal", "list_bridge_proposals"}
)


def is_ring_3(tool_name: str) -> bool:
    """Anything not in Ring 1 or Ring 2 is Ring 3: never callable here."""
    return tool_name not in RING_1_TOOLS and tool_name not in RING_2_TOOLS
