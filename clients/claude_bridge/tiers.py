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

Both sets are maintained to the live native registry: 40 published tools after
the version-2 retirement of 2026-12-02 (computed that day with list_tools()
against these sets: 3 destructive, 36 base, 1 held, 0 unclassified; at v1.23.0,
measured 2026-11-11, it was 53: 4, 48, 1, 0). BASE_TOOLS names no retired tool
since 2026-12-02 (see the note above it); DESTRUCTIVE_TOOLS still names the
retired tools it held, post_fix_verify among them, because it only adds a
gate. The table was first frozen from the 94-tool registry (v1.11.0,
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

where_did_i_leave_off is in the STEP-UP tier (a remote call requires the
owner's tap). HISTORY: it was placed here when the door CONSUMED handoffs on
read (retired for every later reader). Since the signature ledger
(2026-08-31) the door SIGNS each handoff it shows for its own reader and hides
it from nobody; the tier stands for the reasons that remain (the door shows
the whole working state and writes the signature ledger), and the reason text
sent to a seat says so (corrected 2026-12-01, the runway; the tier itself is
unchanged). Ordinary remote boots use arrive_lineage, which is base tier.
Since the owner's ruling R6 (2026-12-01, built 2026-12-02) a connection whose
own authorize the owner tapped is not asked again for this door; see
APPROVED_CONNECTION_TOOLS below. The tier itself is unchanged.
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
        # The whole working state, and it SIGNS each handoff it shows for its
        # reader (signature ledger, 2026-08-31; before that it consumed them,
        # which is why it was placed here). Step-up tap on a remote seat.
        # Remote seats are steered to arrive_lineage (base tier) for ordinary
        # boots.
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
        # RETIRED on the server 2026-12-02 (version 2); kept HERE on purpose,
        # because this set only adds a gate: if it is ever un-retired it must
        # still step up.
        "post_fix_verify",
    }
)

# The base tier: published tools a remote seat may call with a valid token.
#
# NO RETIRED NAME (Task 9 of October's plan 2, carried into version 2 by the
# owner's ruling R3; built 2026-12-02). This set used to keep the 48 names
# retired on 2026-09-06 so un-retiring one was a one-line edit; 39 of them sat
# here, and the twelve version-2 retirements of 2026-12-02 joined them. All
# 51 are gone: a base grant naming a tool the server refuses is a grant nobody
# can exercise, and a reader of this list could not tell it from a live one. A
# name that is not published never reaches this classification anyway
# (mcp_native._known_tool refuses it first), so removing them changes no call.
# Un-retiring a tool now means classifying it here again, which is the human
# decision the drift guard asks for. tests/test_claude_bridge_tiers.py holds
# this set to no retired name. (At the first freeze, 94 - 12 = 82 tools.)
# The 2026-08-27 handoff_archaeology entry and its reason left with it.
# DESTRUCTIVE_TOOLS still names retired tools on purpose: that set only adds
# a gate.
BASE_TOOLS: frozenset[str] = frozenset(
    {
        "compass_check",
        "record_insight",
        "archive_exchange",
        "record_learning",
        "recall_insights",
        "check_mistakes",
        "record_open_thread",
        "resolve_thread_by_id",
        "get_open_threads",
        "handoff",
        "close_session",
        "arrive",
        "arrive_lineage",
        "spiral_status",
        "spiral_reflect",
        "spiral_inherit",
        "my_toolkit",
        "start_here",
        "nape_ack",
        "nape_summary",
        "thread_touch",
        "thread_get_touches",
        "reflexive_surface",
        "prior_for_turn",
        "triage_threads",
        "self_model",
        "context_retrieve",
        # "post_fix_verify" REMOVED from base 2026-08-10 (red-team F-02) —
        # it is now in DESTRUCTIVE_TOOLS above. Do not re-add: it executes
        # caller-supplied commands and HTTP requests on this host.
        "connectivity_status",
        "current_policies",
        "inspect_claim",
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
        "This door shows the whole working state and signs each handoff it shows "
        "for its own reader (signing hides a handoff from nobody), so on a remote "
        "connector the owner approves it first. For an ordinary arrival use "
        "arrive_lineage (the lineage door) or arrive (the foyer), which sign "
        "nothing."
    ),
}


# THE TAP DROPPED FOR SEATS ALREADY APPROVED (the owner's ruling R6 of
# 2026-12-01: no per-call approval tap on the full door for a seat he has
# already approved; HQ's reading of 2026-12-02: per SEAT
# NAME on an approved connection). These tools stay in the step-up tier
# (classify() is unchanged, so the drift guard and every other caller see the
# same tier), and the gate in mcp_native skips the per-call tap ONLY when the
# calling token family carries the owner's own tap from its authorize
# (oauth.family_owner_tapped on a live record) AND the call's source_instance
# is, exactly, a name his own tap already approved for this tool on that same
# family (oauth.family_seats). Any other call meets the same step_up_required
# as before, word for word. One tool only: the full door.
APPROVED_CONNECTION_TOOLS: frozenset[str] = frozenset({"where_did_i_leave_off"})
assert APPROVED_CONNECTION_TOOLS <= DESTRUCTIVE_TOOLS, "waiver must name a step-up tool"


def waived_for_approved_seat(
    tool_name: str, owner_tapped: bool, seat, remembered_seats
) -> bool:
    """True iff this step-up tool needs no per-call tap for this caller: the
    tool is the full door, the caller's family carries the owner's tap, and
    `seat` is a string found EXACTLY among the names remembered on it."""
    return (
        owner_tapped is True
        and tool_name in APPROVED_CONNECTION_TOOLS
        and isinstance(seat, str)
        and bool(seat)
        and seat in tuple(remembered_seats or ())
    )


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
