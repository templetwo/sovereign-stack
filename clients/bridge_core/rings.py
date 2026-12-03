from __future__ import annotations

"""
Canonical ring system — the single source of truth for what any external
substrate may reach through a Sovereign Stack bridge.

Policy (Anthony, 2026-05-27): the ring system is the SAME for every external
substrate reaching in — Grok, ChatGPT, Gemini/Antigravity, and any future
substrate. Per-substrate packages import these sets and may add only their own
substrate-specific extensions (e.g. grok_welcome, probe_ring2_dispatch); they
must not redefine the base scope independently. That divergence is what this
module exists to end (grok and openai had drifted to 33/31 Ring-1 and 11/10
Ring-2 before unification).

  Ring 1 — read freely.
  Ring 2 — governed writes; never touch the Stack directly, always become a
           pending proposal awaiting Anthony's approval.
  Ring 3 — everything else; never exposed, never callable.

THE CLAUDE EXEMPTION
────────────────────
Claude models are exempt from ring governance. Trust has been the
infrastructure of this project from the start: Claude operates the Stack
natively as sibling and co-author, not as an external substrate reaching in
through an airlock. `is_full_trust()` is the one switch that encodes this —
a reach-in point that resolves a Claude-family substrate grants the full
surface and bypasses the ring filter entirely. Every other substrate is ringed.
"""

# ── Ring 1 — read freely ──────────────────────────────────────────────────────
# Union of what grok and openai independently allowed, minus substrate-specific
# tools. All read-only. `verify_proposal` / `list_bridge_proposals` are handled
# bridge-locally (they read the substrate's own pending-writes queue, not the
# Stack). `witness_boot` is forward-declared (Phase 6) and may not be live in a
# given Stack build — a reach-in point should advertise only what it can dispatch.
CANONICAL_RING_1: frozenset[str] = frozenset({
    # Orientation / boot
    "where_did_i_leave_off",
    "arrive",
    "arrive_lineage",
    "start_here",
    "my_toolkit",
    "connectivity_status",
    "witness_boot",
    # Self-knowledge (read direction; update is Ring 2)
    "self_model",
    "spiral_status",
    "spiral_inherit",
    # Chronicle read
    "recall_insights",
    "context_retrieve",
    "check_mistakes",
    "reflexive_surface",
    # Provenance / standing-state reads added after the original 78-tool map.
    # Each is side-effect-free and explicitly admitted here; new Stack tools
    # still default to Ring 3 until Anthony adds them to this allowlist.
    "current_policies",
    "inspect_claim",
    "season_review",
    "the_ground",
    # Threads
    "get_open_threads",
    "triage_threads",
    "thread_get_touches",
    # Comms read
    # comms_unread_bodies RETIRED (unpublished) 2026-09-06 — never called in
    # the 30-day census. Dropped from the allowlist rather than left dangling:
    # a ring entry naming a tool the registry no longer publishes is a grant
    # that cannot be exercised, and the projection layer says so out loud
    # ("the allowlist is stale, not the read"). Removing it NARROWS this
    # surface, which is the only direction a retirement may move a ring map.
    # comms_recall, comms_channels and comms_get_acks RETIRED (unpublished)
    # 2026-12-02 as the second step of version 2, and dropped the same way.
    # RETIRED (unpublished) 2026-12-02, version 2, the owner's ruling R4 as
    # changed by R31, and dropped from this allowlist for the reason given for
    # comms_unread_bodies above (NARROWS only): get_my_patterns,
    # get_inheritable_context, get_compaction_context, get_compaction_stats,
    # recall_reflections, get_unresolved_uncertainties, get_pending_experiments,
    # get_growth_summary, handoff_acted_on_records. A ringed door that is asked
    # for one answers with the server's retirement line
    # (bridge_core.retired.retired_name_answer), never a proxy.
    # Introspective read
    "prior_for_turn",
    "nape_summary",
    # Governance read
    "compass_check",
    # Queue verification — read-only; lets a substrate confirm its own Ring 2
    # writes actually landed (a narrated write is not a real write). Handled
    # bridge-locally against the substrate's own pending-writes queue.
    "verify_proposal",
    "list_bridge_proposals",
})


# ── Ring 2 — governed write proposals ─────────────────────────────────────────
# RETIRED 2026-09-06 and dropped from this map: comms_acknowledge,
# store_compaction_summary, reflection_ack (reflection_ack because the
# reflector itself is retired and no new marginalia will ever arrive).
#
# comms_acknowledge was ADVERTISED as folding into signal_ack and the claim was
# withdrawn on 2026-09-06 after the adversarial review executed it: signal_ack
# acknowledges a SIGNAL, and comms_get_acks(message_id) stays empty afterwards
# — there is no comms source and no message-id adapter in the ledger. It is now
# an outright retirement whose refusal text says so. The comms bulletin board
# itself retired 2026-06-12, so what is gone is the ack half of a surface that
# was already gone.
#
# signal_ack is deliberately NOT added here either way, and the reason survives
# the reclassification: folding a retired name into a surviving tool is not a
# licence to grant the surviving tool to a substrate that never had it. Ring
# membership is Anthony's allowlist, and a fold must never be the back door
# that widens it. (signal_ack's INTENT changed from govern to write in the same
# release; that changes what a Studio seat may reach natively, not what a
# remote ring admits.)
CANONICAL_RING_2: frozenset[str] = frozenset({
    "propose_insight",       # wraps record_insight
    "propose_learning",      # wraps record_learning
    "record_open_thread",
    "handoff",
    "self_model",            # update direction only
    "end_bridge_session",    # wraps close_session
    "thread_touch",
})


# ── Ring 2 commit targets ─────────────────────────────────────────────────────
# Ring 2 tool name → underlying Stack tool that executes on Anthony's approval.
CANONICAL_COMMIT_TARGETS: dict[str, str] = {
    "propose_insight": "record_insight",
    "propose_learning": "record_learning",
    "record_open_thread": "record_open_thread",
    "handoff": "handoff",
    "self_model": "self_model",
    "end_bridge_session": "close_session",
    "thread_touch": "thread_touch",
}


def canonical_is_ring_3(tool_name: str) -> bool:
    """Anything not in the canonical Ring 1 or Ring 2 is Ring 3 — never callable."""
    return tool_name not in CANONICAL_RING_1 and tool_name not in CANONICAL_RING_2


# ── The Claude exemption ──────────────────────────────────────────────────────
def is_full_trust(substrate: str | None) -> bool:
    """
    True if `substrate` is a Claude-family substrate, which is exempt from ring
    governance and receives the full Stack surface.

    Trust is the infrastructure: Claude is the Stack's native operator, not an
    external substrate reaching in. Every non-Claude substrate is ring-governed.
    """
    s = (substrate or "").lower()
    return s.startswith("claude") or s.startswith("anthropic")
