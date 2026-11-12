"""
Tool tiers for the Claude connector — "unfiltered identity, gated blast radius".

The Claude seat sees and may call the ENTIRE native tool surface (no ring
filtering — Claude operates the Stack natively, per the v1.5.2 full-trust
frame). What is gated is blast radius: a small destructive tier requires a
per-use step-up approval through the Door That Asks before it executes.

Classification is FAIL-CLOSED three ways:
  - DESTRUCTIVE_TOOLS       → step-up required, always.
  - BASE_TOOLS              → allowed with a valid audience-bound access token.
  - anything else           → step-up required. A tool registered after this
    review (or a typo'd name) is treated as destructive until a human
    classifies it into BASE_TOOLS. New capability never silently lands in
    the remote seat's base tier.

Both sets are maintained to the live native registry: 53 published tools at
v1.23.0 (measured 2026-11-11 with list_tools(); 4 destructive, 48 base, 1 held,
0 unclassified). The sets also still classify the 48 tools retired on
2026-09-06 (server.RETIRED_TOOLS), on purpose, so un-retiring one is a one-line
edit. The table was first frozen from the 94-tool registry (v1.11.0,
2026-07-04) and has since been kept current as tools were added (record_catch /
the_ground, then the call-first heartbeat boot tool). The classification is
current; only prose lags.
When the native registry grows, the new tool trips the unknown→step-up path on
first remote use, which is the signal to classify it here.

Spec-category mapping (ratified 2026-07-04 build spec, item 6):
  policy mutation      → set_policy
  deletion/retirement  → supersede_insight, retire_hypothesis, metabolize,
                         guardian_quarantine
  service control      → govern, synthesize_now (paid API run),
                         watch_cancel, watch_resample, guardian_baseline
  protected drawer     → open_protected_record (content+stakes retrieval;
                         listing thresholds and declining stay base tier —
                         they surface no protected content)
  token minting        → no native MCP tool mints tokens (verified against
                         the registry); minting surfaces are the OAuth
                         endpoints and the Door itself, which carry their
                         own human gates.

Handoff-consuming side effect: where_did_i_leave_off CONSUMES unconsumed
handoffs on read. To stop a remote Claude seat from silently eating handoffs
addressed to whoever boots next at HQ, it is placed in the STEP-UP tier (a
remote consume requires a human tap). Ordinary remote boots use the
side-effect-free arrive_lineage, which is base tier.
"""

from __future__ import annotations

DESTRUCTIVE_TOOLS: frozenset[str] = frozenset(
    {
        # policy mutation
        "set_policy",
        # deletion / retirement / surfacing-destruction
        "supersede_insight",
        "retire_hypothesis",
        "metabolize",
        "guardian_quarantine",
        # service control / cost-bearing triggers
        "govern",
        "synthesize_now",
        "watch_cancel",
        "watch_resample",
        "guardian_baseline",
        # protected drawer content
        "open_protected_record",
        # side-effect: CONSUMES unconsumed handoffs on read. A remote claude.ai
        # seat must not silently eat handoffs addressed to whoever boots next at
        # HQ — require a step-up tap. Remote seats are steered to the
        # side-effect-free arrive_lineage (base tier) for ordinary boots.
        "where_did_i_leave_off",
        # ARBITRARY OUTBOUND HTTP + PROCESS EXECUTION on this host. Red-team
        # finding F-02 (2026-08-10): this sat in BASE_TOOLS, between
        # guardian_status and self_model, reading like a status query. It takes
        # caller-supplied probe dicts and turns them into urlopen() and
        # subprocess.run(). Note shell=False was never the safe branch — it
        # declines to interpret metacharacters while still executing the named
        # binary. The tool itself now fails closed (see post_fix_tools.py:
        # probe capability gate); this demotion is the second layer, so a
        # remote seat must take an explicit step-up before it can even try.
        "post_fix_verify",
    }
)

# The remainder of the live registry at freeze time (94 - 12 = 82 tools).
BASE_TOOLS: frozenset[str] = frozenset(
    {
        "route",
        "derive",
        "scan_thresholds",
        "compass_check",
        "record_insight",
        "archive_exchange",
        "recall_exchange",
        "list_exchanges",
        "record_learning",
        "recall_insights",
        "check_mistakes",
        "record_open_thread",
        "resolve_thread",
        "resolve_thread_by_id",
        "get_open_threads",
        "get_inheritable_context",
        "handoff",
        "close_session",
        "arrive",
        "arrive_delta",
        "arrive_lineage",
        "ask_scribe",
        "spiral_status",
        "spiral_reflect",
        "spiral_inherit",
        "comms_recall",
        "comms_unread_bodies",
        "comms_channels",
        "my_toolkit",
        "start_here",
        "nape_observe",
        "nape_honks",
        "nape_ack",
        "record_prior_alignment",
        "prior_alignment_summary",
        "nape_honks_with_history",
        "nape_summary",
        "comms_acknowledge",
        "comms_get_acks",
        "thread_touch",
        "thread_get_touches",
        "handoff_acted_on",
        "handoff_acted_on_records",
        # 2026-08-27: read-only archaeology over the same store its two
        # siblings above already reach at BASE. Classified deliberately, per
        # the drift guard: step-up here would put the WRITE path (`handoff`,
        # BASE) at a lower bar than the READ path, which is not conservatism,
        # it is inconsistency. Recovers 286 consumed handoffs that no tool
        # could return; adds no capability the connector did not already have
        # over this store.
        "handoff_archaeology",
        "reflexive_surface",
        "prior_for_turn",
        "triage_threads",
        "recall_reflections",
        "reflection_ack",
        "list_protected_thresholds",
        "decline_protected_record",
        "agent_reflect",
        "mark_uncertainty",
        "resolve_uncertainty",
        "record_collaborative_insight",
        "record_breakthrough",
        "propose_experiment",
        "complete_experiment",
        "end_session_review",
        "get_growth_summary",
        "get_my_patterns",
        "get_unresolved_uncertainties",
        "get_pending_experiments",
        "store_compaction_summary",
        "get_compaction_context",
        "get_compaction_stats",
        "guardian_status",
        "guardian_scan",
        "guardian_alerts",
        "guardian_audit",
        "guardian_report",
        "guardian_mcp_audit",
        "self_model",
        "session_handoff",
        "context_retrieve",
        # "post_fix_verify" REMOVED from base 2026-08-10 (red-team F-02) —
        # it is now in DESTRUCTIVE_TOOLS above. Do not re-add: it executes
        # caller-supplied commands and HTTP requests on this host.
        "watch_status",
        "connectivity_status",
        "stack_write_check",
        "current_policies",
        "inspect_claim",
        "link_threads",
        "season_review",
        # The Ground — catch ledger (2026-07-13). the_ground is read-only
        # aggregation (same shape as inspect_claim/season_review). record_catch
        # is an append-only chronicle write with no deletion/retirement/service-
        # control/protected-drawer shape — same classification as record_insight.
        "the_ground",
        "record_catch",
        # THE DESCENT — the close index (2026-10-08). descend is a pure read
        # over the close store through the same supersession + protected filter
        # The Ground uses, the same kind of tool as the_ground. Held at step-up
        # from its landing until Anthony classified it BASE on 2026-10-10
        # (20:3x EDT, relayed by HQ). Lifted out of HELD_UNCLASSIFIED below.
        "descend",
        # The signal ledger's reader (2026-11-11). Held at step-up from the
        # 2026-09-06 release until Anthony's ruling, multiple-choice gate,
        # 2026-11-11 22:20:23 EST: "Fix the two holes, then no-tap". The two
        # holes were the list rows carrying a withheld concern in other fields
        # (closed in signal_ledger.withhold_protected_concerns) and a step-up
        # bound to another call's Door row (closed in elevation._door_request).
        # Lifted out of HELD_UNCLASSIFIED below; signal_ack stays held.
        "signals_summary",
        # Heartbeat — the call-first boot tool. Read-only liveness + grounding +
        # routing, no side effects, no credentials. It is the SAFE first call on
        # the connector and MUST stay callable untapped, so it is base tier
        # (never destructive).
        "heartbeat",
    }
)

# Sanity: the two sets must never overlap. (Module-load assertion, cheap.)
assert not (DESTRUCTIVE_TOOLS & BASE_TOOLS), "tier sets overlap"

TIER_BASE = "base"
TIER_STEP_UP = "step_up"

# Per-tool human-readable WHY a step-up tap is required, folded into the refusal
# 'detail' so a remote seat (and the human it relays to) understands the tap is
# protecting something specific, not bureaucratic friction. Absent tools fall
# back to the generic Door messaging in the refusal.
STEP_UP_REASONS: dict[str, str] = {
    "where_did_i_leave_off": (
        "This door CONSUMES the unconsumed handoffs addressed to whoever boots "
        "next at HQ, so it needs Anthony's tap — a remote seat must not silently "
        "eat handoffs meant for the next boot. For an ordinary arrival use "
        "arrive_lineage (the calm door) or arrive (the foyer), which read without "
        "consuming."
    ),
}


def step_up_reason(tool_name: str) -> str | None:
    """The human-readable reason this tool taps, if one is registered."""
    return STEP_UP_REASONS.get(tool_name)


# Live native tools DELIBERATELY left unclassified, with the reason and date.
#
# `classify()` does not read this set — an unclassified tool already falls to
# step-up, which is the fail-closed default and exactly the behaviour wanted
# here. The set exists so the registry drift guard can tell "held at a human's
# gate" from "somebody forgot to classify a new tool", and so a reader of this
# module finds the decision written down instead of inferring it from absence.
#
#   signal_ack — STILL HELD. The signal-ledger branch shipped it and
#   signals_summary in BASE_TOOLS. The cross-substrate review of 2026-09-06
#   (Astra, Codex seat) named it as a P1: this module's contract at the top of
#   the file reserves a new base classification for a human, and the release
#   does not widen the outside Claude surface. Anthony's trusted-seat surface
#   is the bridge's seat path, not the remote base tier. Both were held then.
#   Anthony's ruling of 2026-11-11 (multiple-choice gate, 22:20:23 EST, "Fix
#   the two holes, then no-tap") lifted signals_summary only; signal_ack, which
#   closes a signal, stays held and steps up.
#
#   signals_summary — HELD 2026-09-06 → 2026-11-11, now CLASSIFIED BASE (see
#   BASE_TOOLS), on the ruling above, after the two holes it names were fixed.
#
#   descend — HELD 2026-10-08 → 2026-10-10, now CLASSIFIED BASE (see
#   BASE_TOOLS). Anthony's word on 2026-10-10: classify it BASE, the same as
#   the_ground. The hold did its job: the classification is his, recorded.
HELD_UNCLASSIFIED: frozenset[str] = frozenset(
    {
        "signal_ack",
    }
)


def classify(tool_name: str) -> str:
    """Fail-closed tier classification. Unknown tools require step-up."""
    if tool_name in DESTRUCTIVE_TOOLS:
        return TIER_STEP_UP
    if tool_name in BASE_TOOLS:
        return TIER_BASE
    return TIER_STEP_UP
