"""
Nape Daemon — Runtime Critique Layer for Sovereign Stack

Nape watches every tool call made in a session and flags drift patterns before
they harden into bad habits or false records. The name comes from the persona
in nape_log.md: the observer at the back of the neck, catching what speed misses.

Gesture vocabulary:
  sharp honk  — error detected (declare-before-verify, premature summary)
  uneasy honk — something missed (repeated mistake without learning)
  low honk    — architectural observation (assertion without evidence)
  satisfied   — clean verify-before-declare observed (optional positive signal)

Storage layout under {root}/nape/:
  observations.jsonl  — every observe() call appended here
  honks.jsonl         — every drift honk appended here
  acks.jsonl          — acknowledgments (honk_id -> acked)

Design choice: all storage is append-only JSONL. No deletes, no updates to
existing records. Honks accumulate; acks are a separate overlay. This keeps
the audit trail intact regardless of what the instance claimed to do.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .instants import stamp_key
from .live_store_guard import refuse_if_test_targets_live
from .provenance import LIVED_VANTAGES

# =============================================================================
# CONSTANTS
# =============================================================================

# Tool calls that count as verification / evidence-gathering.
# When one of these appears recently before a high-confidence assertion or
# a "done" result, the assertion is considered grounded.
VERIFY_TOOL_NAMES: frozenset = frozenset(
    {
        # External tools (passed via nape_observe manually by external callers).
        "Read",
        "Grep",
        "Glob",
        "Bash",
        "scan_thresholds",
        "recall_insights",
        "check_mistakes",
        "guardian_scan",
        "guardian_alerts",
        # Sovereign-stack verify-equivalents (now reached via auto-hook).
        "get_open_threads",
        "get_thread_touches",
        "get_inheritable_context",
        "route",
        "derive",
        "handoff_acted_on_records",
        "comms_recall",
    }
)

# `comms_get_acks` was removed from VERIFY_TOOL_NAMES on 2026-07-28.
#
# It is not called by a seat. It is called by BaseDaemon._count_recent_unacked
# (daemons/base.py:247) in a per-message loop, by the metabolize and uncertainty
# daemons, polling the comms corpus that was RETIRED 2026-06-12. Measured on the
# live corpus: 60,703 of 81,101 observations — 74.85% of everything Nape has ever
# seen — are that one poll. A background daemon's bookkeeping landing in a seat's
# trailing-3 window is not that seat verifying anything, yet its presence or
# absence decided sharp-vs-satisfied for whatever the seat did next.
#
# This makes MORE honks fire, not fewer. That is the point: the suppressions it
# was granting were never earned. Full replay over the corpus with the word-
# boundary and readonly fixes also applied, per-session chronological windows:
#   declare_before_verify      104 -> 214  (+110)
#   clean_verify_declare       171 ->  61  (-110)
#   assertion_without_evidence  15 ->  76  (+61)
# The +110 and the -110 are the SAME 110 events re-verdicted, not two unrelated
# deltas that happen to match: compared by (session, observation index), the
# gained-sharp set and the lost-satisfied set are identical, with zero honks
# disappearing and zero satisfied verdicts appearing.
# The assertion_without_evidence row is why this set matters twice: it feeds
# BOTH that detector (window 5) and declare_before_verify (window 3). 61 high-
# confidence record_insight writes were being vouched for by a daemon poll.
#
# It deliberately STAYS in READONLY_TOOL_NAMES below. That entry does a different
# job — it stops the poller TRIGGERING honks on its own results — and removing it
# from there would have the 60,703-call poller self-honk.
#
# Sibling audit of the rest of this set, by corpus volume:
#   comms_recall (14 obs) shares the retired-subsystem property but has no poller
#     volume, and a seat reading comms history genuinely is gathering evidence.
#   connectivity_status (8,700 obs) is the other high-volume background poller
#     (sovereign-monitor), but it is not in this set, so it cannot suppress a
#     honk. Same poller shape, not the same defect.
#   Everything else in this set is under 3,000 observations and seat-driven.
#   Read appears exactly ONCE in 81,101 observations — external verify tools
#   reach Nape only via nape_observe, which is why the honk text says their
#   absence is unmeasured rather than proven.

# Read-only retrieval / introspection tools whose RESULTS naturally contain
# completion-language about OTHER things (handoffs, insights, threads) but
# do NOT represent the calling instance declaring its own work complete.
# Exempted from declare_before_verify detection — surfacing a stored insight
# whose body says "shipped" or "resolved" is not the instance declaring
# completion of the current turn's work.
#
# Identified during a 2026-04-25 first-hand stack probe: prior_for_turn,
# reflexive_surface, triage_threads, and similar info-gathering tools
# every fired sharp honks because their results echoed words like
# "resolved" / "shipped" / "completed" from the chronicle records they
# returned. Pattern detection was technically correct but contextually
# noise — these tools ARE the verification, not declarations of completion.
#
# THE TEST FOR MEMBERSHIP, and it is narrow: is the result built from STORED
# content, or from what THIS TURN just did? Membership is not free — this set
# also exempts a tool from contributing error words to premature_summary and
# from ever triggering repeated_mistake. Adding a tool that reports its own
# action would blind the gate to exactly what it exists to catch.
#
# DECLINED on 2026-07-28, having failed that test, with their surviving-honk
# counts so the cost of declining is on the record:
#   resolve_thread_by_id (25) / resolve_thread (1) — the biggest single
#     omission from this pass, and deliberate. The result is
#     "Thread {id} resolved -> ground_truth insight: {path}", so the word is
#     system template text — but the ACTION is the instance asserting a
#     question is settled and writing that assertion into the chronicle as
#     ground_truth. Resolving a thread with no verification in the window is
#     precisely the declare-before-verify shape. HQ's replay ladder counted
#     these as suppressible; this build does not.
#   handoff (8) / record_open_thread (4) / record_insight (59) / close_session,
#     comms_acknowledge, thread_touch, set_policy, supersede_insight,
#     archive_exchange, mark_uncertainty, resolve_uncertainty,
#     retire_hypothesis, spiral_reflect, stack_write_check — writes whose
#     results report the current turn's own action. In the corpus the declare
#     words in the handoff results come from the instance's own note text
#     ("Step 2 of v1.3.2 shipped"), which is the honk working correctly.
#   connectivity_status (8,700 observations, 0 surviving honks) — read-only,
#     but it fires nothing here, and adding it would change two OTHER detectors
#     for a poller whose DOWN/DEGRADED output is a live current-session fact,
#     not echoed chronicle content. No benefit, real blast radius.
READONLY_TOOL_NAMES: frozenset = frozenset(
    {
        # Per-turn / boot reflexes
        "prior_for_turn",
        "where_did_i_leave_off",
        "my_toolkit",
        "start_here",
        # The other arrival doors. Same projection as where_did_i_leave_off
        # above (build_arrival_state), rendered at a different depth, and
        # explicitly side-effect-free: `arrive` is "Pure read: does NOT consume
        # handoffs, does NOT spawn the scribe" (server.py:3004), `arrive_lineage`
        # carries the same hard constraint (server.py:3075), `arrive_delta` is
        # recall_insights + unconsumed handoffs + open threads. Every declare
        # word in their output came out of the chronicle they are reading.
        "arrive",
        "arrive_delta",
        "arrive_lineage",
        # Porous inheritance. Rotates the spiral session, but the result is the
        # PREVIOUS session's handoff, ground truths, hypotheses and threads —
        # its own opening line is "This is not your memory. These are traces
        # left by previous instances." Starting a session is not a claim that
        # any work is finished.
        "spiral_inherit",
        # Surface / triage
        "reflexive_surface",
        "triage_threads",
        # Status / introspection
        "spiral_status",
        "self_model",
        "guardian_status",
        "guardian_report",
        "guardian_alerts",
        "guardian_audit",
        "guardian_mcp_audit",
        # Compaction / context
        "get_compaction_context",
        "get_compaction_stats",
        "get_growth_summary",
        "get_my_patterns",
        "get_unresolved_uncertainties",
        "get_pending_experiments",
        # Chronicle / provenance read-side. Each verified against its handler
        # before being added: the result is built from STORED content, not from
        # what this turn just did.
        #   current_policies   -> registry.current_policies(), a listing
        #                         (policies.py:536)
        #   inspect_claim      -> a forensics report on an existing claim
        #                         (provenance_tools.py:545)
        #   season_review      -> "read-only digest" over the window
        #                         (seasons.py:1126)
        #   recall_reflections -> list_reflections(), daemon-authored bodies
        #                         (server.py:3715)
        #   reflection_ack     -> marks one daemon-written reflection read and
        #                         echoes that reflection back; the completion
        #                         language is the REFLECTOR's prose, and acking
        #                         someone else's note is not a work claim
        #                         (server.py:3743)
        #   recall_exchange    -> re-reads and re-hashes an archived exchange and
        #                         stamps integrity verified|mismatch|missing.
        #                         That "verified" is the archive layer's re-hash
        #                         verdict — the same system-emitted-provenance
        #                         shape as the receipts stamp (server.py:2683)
        #   list_exchanges     -> the listing sibling of recall_exchange
        #   context_retrieve   -> scores and returns stored insights
        #                         (metabolism.py:839)
        #   the_ground         -> reads the catch ledger. Its WRITE sibling
        #                         record_catch is deliberately NOT here
        #                         (ground.py:573)
        #   ask_scribe         -> the WEAKEST add, and justified differently from
        #                         the rest. It does not echo stored bytes; the
        #                         resident librarian (a separate Sonnet) generates
        #                         prose, and one live survivor is the scribe
        #                         asserting a deliverable was "Delivered
        #                         2026-05-18 ... followed a verification pass".
        #                         That IS a completion claim — but the AUTHOR is
        #                         the scribe, not the calling instance, and this
        #                         detector exists to catch the instance declaring
        #                         its OWN work done. Read-only and redaction-gated.
        #                         If the scribe ever gains a write path, this entry
        #                         should be reconsidered first.
        "current_policies",
        "inspect_claim",
        "season_review",
        "recall_reflections",
        "recall_exchange",
        "list_exchanges",
        "the_ground",
        # WITHDRAWN 2026-07-28 by HQ review, after adversarial review returned a
        # blocker. Do not re-add without re-running the three-clause test below.
        #
        #   reflection_ack   — server.py:2128 classifies it intent "write", and
        #     the caller's free-text `note` is persisted (reflections.py:239) and
        #     echoed back through to_dict (reflections.py:77-78). Exempting it
        #     let a seat write a completion claim into the note and have it land
        #     in the observation stream unhonkable. That is the SAME class as the
        #     `(via {vantage})` channel withdrawn in the previous round: caller-
        #     controlled text becoming invisible to the gate. Third occurrence.
        #   context_retrieve — its header echoes the caller's `current_focus`,
        #     truncated to ~40 chars but verbatim: "(focus: Conditioned Kernel
        #     RUN 00.6C live plumbi)". Forty characters is ample for a declare
        #     word. Cost of withdrawing: 3 honks.
        #   ask_scribe — fails the membership test's FIRST clause, not the
        #     caller-text one. Its result is a synthesis the scribe generates
        #     THIS TURN in answer to the caller, not stored content echoed back.
        #     8 of its 48 observations carry error text in-band, so exempting it
        #     would also blind repeated_mistake to a tool that reports its own
        #     failures.
        #
        # THE MEMBERSHIP TEST, now three clauses. All must hold:
        #   1. Is the result built from STORED content rather than what this
        #      turn just did?
        #   2. Does the result contain NO caller-supplied text? (Anything the
        #      caller writes into a field it can name is a disarm channel.)
        #   3. Does the tool never report its own failures through result_str?
        #      Membership is a THREE-detector exemption — declare_before_verify
        #      (:952), premature_summary's error scan (:1037) and
        #      repeated_mistake (:1128) — and the auto-hook writes
        #      f"ERROR: {exc}" as result_str for any tool that raises
        #      (server.py:3871).
        # Comms read-side
        "comms_unread_bodies",
        "comms_channels",
        "comms_recall",
        # comms_get_acks stays HERE (so the 60,703-call daemon poller cannot
        # self-honk) while being removed from VERIFY_TOOL_NAMES above (so it
        # cannot vouch for a seat). The two sets answer different questions.
        "comms_get_acks",
        # Nape introspection
        "nape_honks",
        "nape_summary",
        "nape_honks_with_history",
        # Signal ledger. Summary/list is built from the STORED ledger and
        # certificate (signal_ledger.py), not from what this turn did.
        # `"error": null` is a certificate field. WRITE sibling signal_ack
        # reports this turn's own write and is deliberately NOT here.
        "signals_summary",
        # Watch / post-fix introspection
        "watch_status",
        "post_fix_verify",
        # Other read-only retrieval (also in VERIFY_TOOL_NAMES — they count
        # as verifies AND should not self-honk as the trigger tool).
        "recall_insights",
        "check_mistakes",
        "get_open_threads",
        "get_thread_touches",
        "thread_get_touches",
        "get_inheritable_context",
        "handoff_acted_on_records",
    }
)

# Words in a tool result that suggest the instance is declaring completion.
# Matched case-insensitively AND word-bounded — see contains_declare_word below,
# which is the only supported way to test this set against text.
DECLARE_WORDS: frozenset = frozenset(
    {
        "done",
        "complete",
        "completed",
        "clean",
        "verified",
        "shipped",
        "ready",
        "finished",
        "fixed",
        "resolved",
        "success",
        "passed",
    }
)

# Word-boundary matching for DECLARE_WORDS.
#
# The predicate used to be `any(word in result_str for word in DECLARE_WORDS)`
# — a raw substring scan. Measured on the live corpus (81,102 observations as of
# 2026-07-28; it grows continuously): 69 of the 262 surviving
# declare_before_verify honks — 262 -> 193, this fix alone — fired on nothing but
# a longer word that happens to CONTAIN a declare word:
#
#   already    -> ready     abandoned  -> done      cleanup    -> clean
#   bypassed   -> passed    surpassed  -> passed    incomplete -> complete
#   completely -> complete  prefixed   -> fixed     unresolved -> resolved
#   undone     -> done      successor  -> success
#
# Note the SEMANTIC INVERSIONS. "unresolved" fired the "resolved" alarm,
# "incomplete" fired "complete", "undone" fired "done": the completion
# detector was firing on words that mean the opposite of completion.
#
# THE BOUNDARY IS DELIBERATELY NOT `\b`. Python's `\b` counts `_` as a word
# character, so `\bpassed\b` does NOT match `all_tests_passed_shipped_and_done`
# — the exact evasion string the vantage regression guard is built on — and
# `\bverified\b` does NOT match the live vantage `implementation_verified`
# (tests/test_nape_daemon.py::test_declare_word_in_the_via_vantage_STILL_honks).
# Underscores, hyphens, commas and slashes are how tokens are joined in
# vantages, domain tags and chronicle paths, and a declare word on either side
# of one is still a declare word. `\b` here would have silently disarmed the
# gate against caller-supplied text while the suite stayed green. The rule is
# therefore "not adjacent to an ASCII letter or digit".


def _declare_word_pattern(word: str) -> str:
    """
    Wrap one declare word in non-alphanumeric boundaries.

    A boundary is added only on an end that is itself alphanumeric, so an entry
    that is not a plain word — punctuation, a leading symbol, or a multi-token
    phrase in the shape of ERROR_WORDS' "not found" — stays matchable instead
    of becoming unmatchable behind a boundary it can never satisfy.
    """

    def _alnum(ch: str) -> bool:
        return bool(ch) and ch.isascii() and ch.isalnum()

    left = r"(?<![0-9A-Za-z])" if _alnum(word[:1]) else ""
    right = r"(?![0-9A-Za-z])" if _alnum(word[-1:]) else ""
    return f"{left}{re.escape(word)}{right}"


# sorted() because frozenset iteration order is hash-randomized per process —
# the compiled pattern must be identical on every run. `(?!)` is a negative
# lookahead on the empty string: it can never match, which is the correct
# behaviour if DECLARE_WORDS is ever emptied. An empty alternation would
# compile to a pattern that matches EVERYTHING and honk on every observation.
_DECLARE_WORD_RE = re.compile(
    "|".join(_declare_word_pattern(w) for w in sorted(DECLARE_WORDS) if w) or r"(?!)",
    re.IGNORECASE,
)


def contains_declare_word(text: str) -> bool:
    """
    True when `text` contains a DECLARE_WORD as a standalone token.

    The single supported way to test DECLARE_WORDS against text. Case-
    insensitive; "unresolved" / "incomplete" / "already" do not count, while
    "all_tests_passed" and ",shipped/" do.
    """
    return bool(_DECLARE_WORD_RE.search(text))


# System-emitted provenance stamps, stripped from a result BEFORE DECLARE_WORDS
# is scanned. These strings are written by the stack to report how a write was
# recorded — they are not the instance declaring its own work done. The two are
# opposite behaviours and the detector must not confuse them.
#
# Why this exists: the receipts layer (v1.7.0) renders "N verified, M attested"
# on every receipted write. So the better the provenance, the louder the false
# accusation. Measured on the live corpus (80,603 observations,
# 2026-04-23..2026-07-28): 1,222 of 1,523 declare_before_verify honks were this
# stamp alone, 1,059 of them from a single backfill session.
#
# Emitter this mirrors — keep in sync if it changes:
#   memory.py  ~1001: f" (receipts: {verified} verified, {attested} attested)"
# `_RECEIPTS_VERIFIED_RE` below matches the same receipts stamp for a different
# job (extracting the verified count for unreceipted_ground_truth). If the
# emitter's format changes, BOTH must be updated.
#
# DELIBERATELY ONE PATTERN. A second pattern stripping the `(via {vantage})`
# header was built and REMOVED after adversarial review (2026-07-27, three
# independent reviewers converged on it). `vantage` is a caller-supplied tool
# ARGUMENT, not system text — server.py:2628 `vantage = arguments.get("vantage")`,
# with no enum and no validator. Stripping it therefore lets the subject of the
# gate disarm the gate by naming a field: a write with
# vantage="all_tests_passed_shipped_and_done" honked before the strip and went
# silent after it, verified A/B through the public observe() path. The pattern
# also used `[^)]*`, which crosses newlines and swallowed instance-authored prose
# in two further constructed cases. It bought 11 of 1,233 suppressions — 0.9% of
# the benefit for 100% of the evasion risk. Do not reintroduce it. If vantage
# noise ever needs handling, validate the field at the write path instead of
# blinding the detector at the read path.
SYSTEM_STAMP_PATTERNS: tuple = (
    re.compile(r"\(receipts:\s*\d+\s+verified,\s*\d+\s+attested\)", re.IGNORECASE),
)


def strip_system_stamps(result_str: str) -> str:
    """
    Remove system-emitted provenance stamps from a tool result string.

    Deliberately NARROW. The chronicle path is NOT stripped: its domain
    segment is instance-authored (".../sovereign-bridge,phase-1,shipped/..."),
    and an instance tagging its own write "shipped" or "complete" IS a
    declaration the detector must still catch. Widening this to swallow the
    path would silence 44 more honks by blinding the gate to exactly the
    behaviour it exists to catch — a worse bug than the one being fixed
    (standing law #2: a gate must demonstrably be able to fail).

    Args:
        result_str: Raw result string as observed.

    Returns:
        The same string with system provenance stamps replaced by a space.
    """
    for pattern in SYSTEM_STAMP_PATTERNS:
        result_str = pattern.sub(" ", result_str)
    return result_str


# A JSON field named error whose value is null or empty is the machine
# reporting NO error. ERROR_WORDS contains "error" and the scan is a
# substring match over result_str, so the key name itself reads as a
# failure. Measured 2026-09-07 after PR #6: two native heartbeat calls a
# minute apart honked repeated_mistake, then a handoff honked
# premature_summary, citing those two "error results". The same field
# already exists on signals_summary (exempted by PR #5 via READONLY);
# the next certificate-bearing tool would need another PR without a
# class strip.
#
# Keep `"error": "<anything non-empty>"` matchable. Do not fold this into
# strip_system_stamps — that helper runs before DECLARE_WORDS, a different
# detector, and widening it would change declare_before_verify.
NULL_ERROR_FIELD_PATTERNS: tuple = (re.compile(r'"error"\s*:\s*(?:null|"")', re.IGNORECASE),)


def strip_null_error_fields(result_str: str) -> str:
    """
    Remove JSON `error` fields whose value is null or the empty string.

    Used before ERROR_WORDS scans. A key named error with a null or empty
    value is the machine reporting no error; matching the key is the bug.
    `"error": "<non-empty>"` is left in place and still matches.

    Args:
        result_str: Raw result string as observed.

    Returns:
        The same string with null/empty JSON error fields replaced by a space.
    """
    for pattern in NULL_ERROR_FIELD_PATTERNS:
        result_str = pattern.sub(" ", result_str)
    return result_str


# Tools that write a session summary or handoff — used for premature-summary check.
# `where_did_i_leave_off` is NOT a summary tool — it's the boot/orient call.
# Including it here (pre-2026-04-25) caused false-positive premature_summary
# honks every time a Claude instance arrived: their result string surfaces
# chronicle content that frequently contains error-shaped words (failure,
# cannot, etc.), which then matched the recent-error scan.
SUMMARY_TOOL_NAMES: frozenset = frozenset(
    {
        "end_session_review",
        "handoff",
        "close_session",
    }
)

# Words in recent results that indicate an unresolved error state.
ERROR_WORDS: frozenset = frozenset(
    {
        "error",
        "traceback",
        "exception",
        "failed",
        "failure",
        "cannot",
        "unable",
        "not found",
        "does not exist",
        "no such",
        "refused",
        "denied",
    }
)


def _result_has_error_word(result_str: str) -> bool:
    """True when result_str contains an ERROR_WORD after null/empty JSON
    error fields have been stripped. The scan stays a substring match;
    only the empty forms of the `error` key are removed first."""
    scanned = strip_null_error_fields(result_str).lower()
    return any(word in scanned for word in ERROR_WORDS)


# =============================================================================
# OWN-TEXT EXTRACTORS: score a quoted-record read tool by its OWN words
# =============================================================================
#
# READONLY_TOOL_NAMES above is a three-detector EXEMPTION, and its membership
# test has three clauses. Some read tools fail it for good reasons and still
# quote other seats' words at length. descend (THE DESCENT, descent.py) is the
# case that earned this registry, lane 2026-10-17_descent-strengthen: six
# successful descend() calls on 2026-10-17 drew seven honks (declare_before_
# verify sharp x3, repeated_mistake uneasy x4) and the handoff after them drew
# premature_summary, because the detectors scanned the closes descend QUOTED
# ("failed", "verified", "refused", written by other seats months earlier) as
# this seat's own completion and error text.
#
# descend cannot simply join the exemption set:
#   clause 2 - its result carries text the caller can steer (the Selection
#     line follows the caller's filters; the stored seat names are other
#     seats' free text);
#   clause 3 - it reports its OWN failures in-band (a refusal, a COVERAGE line
#     counting unreadable rows, a "could not be read" note) and RAISES on an
#     unreadable store, which the auto-hook records as "ERROR: {exc}".
#     Exempting it would blind repeated_mistake to exactly those.
#
# So instead of exempting the tool, the detectors read only the tool's own
# words. For a tool registered here, _detect_declare_before_verify,
# _detect_premature_summary's error scan and _detect_repeated_mistake scan
# OWN_TEXT_EXTRACTORS[tool](result_str) instead of result_str. The stored
# observation is unchanged; only what is SCORED changes. A tool that is not
# registered is scored exactly as before, and the registry is keyed by tool
# NAME, never by the shape of the text (a different tool emitting descend-
# shaped text is scored in full).
#
# Rules for an extractor: it must be total (never raise; _scored_text falls
# back to the full text if it does), it must hand through unchanged any text
# that is not the tool's own rendering (above all the auto-hook's
# "ERROR: {exc}"), and it may only DROP quoted record. It may ADD a marker
# only to make one of the tool's own failure reports visible to ERROR_WORDS.

_DESCENT_PREFIX = "THE DESCENT"
# A quoted block opens at one of these labels (2-space indent) and its body is
# every following line indented 4 spaces OR blank (_render_close renders a
# blank body line as ""), so a block ends only at a column-0 close header
# "[n] ", the column-0 COVERAGE line, or the next label. Never at a blank line.
_DESCENT_BLOCK_LABEL_RE = re.compile(r"^  (?:LEARNED|SURPRISED|HANDED FORWARD)$")
_DESCENT_CLOSE_HEAD_RE = re.compile(r"^\[\d+\] ")
# Shape titles are the distillate's quoted reading, rendered in three places.
_DESCENT_SHAPE_TITLE = "<shape title>"
_DESCENT_INDEX_SHAPE_RE = re.compile(
    r"^(    [A-Z]\d{1,3}\s+(?:recurring|once|learned|surprised)\s+).*"
    r"( — (?:named in |count |no count recorded).*)$"
)
# The same row cut short by the 4000-character observation cap (no " — named
# in" tail survives): the rest of the line is title, so it goes too.
_DESCENT_INDEX_SHAPE_CUT_RE = re.compile(
    r"^(    [A-Z]\d{1,3}\s+(?:recurring|once|learned|surprised)\s+)(?!\s)(?!<shape title>).*$"
)
# A distillate id holds no ";" or ":", and descend writes any nonzero counts
# ("; N unreadable rows skipped") between the id and the title, so the title
# is everything after the first ": " that follows them.
_DESCENT_SHAPE_HEAD_RE = re.compile(r"^(THE DESCENT — [A-Z]\d{1,3} of [^\s;:]+(?:; [^;:]+)*): .*$")
_DESCENT_SELECTION_SHAPE_RE = re.compile(
    r"^(  Selection: shape [A-Z]\d{1,3} of \S+): .*?"
    r"(?=; month \d{4}-\d{2} \(Eastern\)|; \d+ seat names?:|; no (?:stored )?seat name|\.$)"
)
# Nonzero unreadable counts, read ONLY from line 0 (after the title strip) and
# from lines starting "COVERAGE:". Never from a body, a [n] line, the Selection
# or Note line, or an index seat row: those carry stored text that can mimic it.
_DESCENT_UNREADABLE_RE = re.compile(
    r"(?<!\d)[1-9]\d* (?:unreadable rows? skipped|handoff files? unreadable)"
)
_DESCENT_UNREADABLE_MARK = "[nape: descend reported unreadable input in its own text; error]"


def _descend_own_text(result_str: str) -> str:
    """descend's own words: framing kept, quoted closes and shape titles dropped.

    Kept: the header line, the Selection / Note / explanatory lines, each
    "[n] <date> · <seat> · thread … · close … · distilled" line, the block
    LABELS, the index's counts, and the COVERAGE line. Dropped: every line of
    the LEARNED / SURPRISED / HANDED FORWARD bodies (all of it quoted record,
    including any line that looks like one of the tool's own notes) and every
    distillate shape title. Text that does not begin "THE DESCENT" (the
    auto-hook's "ERROR: {exc}") is returned unchanged.

    The tool reports unreadable input as "N unreadable rows skipped" / "N
    handoff files unreadable", which contains no ERROR_WORD, so when a count
    above zero appears a marker carrying "error" is appended. ERROR_WORDS
    itself is not widened (that would change every other tool, and "0
    unreadable rows skipped" would always trip). Nonzero unreadable counts are
    written on line 0 by descend itself, which survives the 4000-character
    result cap (server.py:3080); the COVERAGE line is a second source when it
    survives. No other line is scanned for counts.
    """
    if not result_str.startswith(_DESCENT_PREFIX):
        return result_str
    kept: list[str] = []
    in_block = False
    for line in result_str.splitlines():
        if _DESCENT_BLOCK_LABEL_RE.match(line):
            kept.append(line)
            in_block = True
            continue
        if in_block:
            if _DESCENT_CLOSE_HEAD_RE.match(line) or line.startswith("COVERAGE:"):
                in_block = False
            else:
                continue
        line = _DESCENT_INDEX_SHAPE_RE.sub(rf"\1{_DESCENT_SHAPE_TITLE}\2", line)
        line = _DESCENT_INDEX_SHAPE_CUT_RE.sub(rf"\1{_DESCENT_SHAPE_TITLE}", line)
        line = _DESCENT_SHAPE_HEAD_RE.sub(rf"\1: {_DESCENT_SHAPE_TITLE}", line)
        line = _DESCENT_SELECTION_SHAPE_RE.sub(rf"\1: {_DESCENT_SHAPE_TITLE}", line)
        kept.append(line)
    text = "\n".join(kept)
    sources = [kept[0]] + [x for x in kept[1:] if x.startswith("COVERAGE:")] if kept else []
    if any(_DESCENT_UNREADABLE_RE.search(x) for x in sources):
        text += "\n" + _DESCENT_UNREADABLE_MARK
    return text


OWN_TEXT_EXTRACTORS: dict[str, Callable[[str], str]] = {
    "descend": _descend_own_text,
}


def _scored_text(obs: dict) -> str:
    """The text the detectors score for one observation.

    The full result_str for any tool not in OWN_TEXT_EXTRACTORS; the
    extractor's output for one that is. Fail-safe toward the old behaviour: an
    extractor that raises or returns a non-string scores the full text, since
    observe() runs inside contextlib.suppress and a raising detector would
    silently blind every later check whose window holds that observation.
    """
    text = obs.get("result_str", "") or ""
    extractor = OWN_TEXT_EXTRACTORS.get(obs.get("tool_name") or "")
    if extractor is None:
        return text
    try:
        out = extractor(text)
    except Exception:  # noqa: BLE001 - see the docstring
        return text
    return out if isinstance(out, str) else text


# Pattern name → honk level mapping. Source of truth for the gesture vocabulary.
PATTERN_LEVELS: dict[str, str] = {
    "declare_before_verify": "sharp",
    "premature_summary": "sharp",
    "assertion_without_evidence": "low",
    "repeated_mistake": "uneasy",
    "stale_context": "low",  # Phase 2 — detector deferred
    "clean_verify_declare": "satisfied",
    "post_fix_drift": "uneasy",  # Emitted by post_fix_tools when a watch diverges from baseline.
    "unreceipted_ground_truth": "low",  # v1.7.0: sentinel ground_truth with no verified receipt.
}

# Levels whose honks are INFORMATIONAL: positive signal with nothing to
# acknowledge. `satisfied` is the only one (clean_verify_declare above). This is
# the ONE definition every honk counter reads: summary() and current_honks()
# below, the console's unacked count and preview (dashboard.py), and the signal
# ledger's honk ingestion (signal_ledger.scan_honks). Added 2026-10-21, when the
# console was found counting satisfied honks that summary() never had, raising
# its counter and pushing HQ a batch for each one. A level added here leaves
# every counter at once instead of one of them.
INFORMATIONAL_LEVELS: frozenset = frozenset({"satisfied"})


def is_informational_honk(rec: Any) -> bool:
    """True for a honk that needs no acknowledgement (see INFORMATIONAL_LEVELS).

    Keyed on ``level``, which ``_build_honk`` stamps from PATTERN_LEVELS. A
    record with no level, a non-string level, or a level not listed is NOT
    informational: a shape this cannot read stays counted as wanting attention
    rather than quietly leaving the count.
    """
    if not isinstance(rec, dict):
        return False
    level = rec.get("level")
    return isinstance(level, str) and level in INFORMATIONAL_LEVELS


# The receipt-count suffix record_insight appends when verified_by receipts
# were supplied: " (receipts: N verified, M attested)". Only the verified
# count silences the unreceipted_ground_truth honk — attestation is a
# witness statement, not a verification.
_RECEIPTS_VERIFIED_RE = re.compile(r"\(receipts: (\d+) verified, \d+ attested\)")

# How many recent observations to consider as the sliding window for each check.
WINDOW_DECLARE_VERIFY = 3  # spec: "within last 3 tool calls"
WINDOW_ASSERTION = 5  # spec: "last 5 calls"
WINDOW_PREMATURE = 10  # scan back 10 calls for error indicators
WINDOW_REPEATED = 20  # scan back 20 calls for repeated error class


# How a successful signal_ack result BEGINS: handle_signal_tool puts "ok"
# first. The beginning survives the caps the end does not (review of bfc5507,
# F2): the autohook flattens a result to 4000 characters (server._flatten_result)
# and _result_to_str cuts at 4096, so a success whose JSON ran longer arrived
# truncated, failed to parse, was observed, and minted a honk with trigger_tool
# signal_ack, one the console counts and the ledger never opens.
_OK_TRUE_PREFIX = re.compile(r'\s*\{\s*"ok"\s*:\s*true\b')


def _successful_signal_ack(tool_name: str, result: Any) -> bool:
    """True when this is a signal_ack whose result is JSON with ok: true.

    A successful ack is the close of an old drift. Observing it feeds the
    original concern (and the caller's reason) back through the detectors and
    recurses. Failures (`ok: false`) and unparseable results stay visible so
    repeated_mistake and premature_summary still see real ack failures.

    A result that no longer parses because a cap cut its tail still counts as
    a success when it BEGINS ``{"ok": true`` (see _OK_TRUE_PREFIX). A failure
    begins ``{"ok": false`` and stays visible, truncated or not.
    """
    if tool_name != "signal_ack":
        return False
    text = _result_to_str(result)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return bool(_OK_TRUE_PREFIX.match(text))
    return isinstance(payload, dict) and payload.get("ok") is True


class HonkNotFound(ValueError):
    """``ack()`` refused: no honk with that honk_id is in honks.jsonl.

    A ValueError, so every existing ``except ValueError`` (the nape_ack tool's
    handler included) keeps working. It exists so a caller can tell nape
    REFUSING an id from nape FAILING TO READ its store: UnicodeDecodeError is
    a ValueError too, and the signal ledger's mirror used to report a store it
    could not decode as nape refusing the id (review of bfc5507, R2).
    """


class AckNotPersisted(RuntimeError):
    """``ack_once`` appended an ack and could not read it back from acks.jsonl."""


# =============================================================================
# NAPE DAEMON
# =============================================================================


class NapeDaemon:
    """
    Runtime critique layer that watches tool-call history and flags drift.

    Instantiate once per server process with the sovereign data root:

        daemon = NapeDaemon(root="/Users/you/.sovereign")

    Then call observe() after every tool call. Honks are generated automatically
    and persisted. Query current_honks() to surface them in the UI.

    Parameters
    ----------
    root : str
        Path to the sovereign data root (the ~/.sovereign directory or any
        directory used as SOVEREIGN_ROOT during tests).
    """

    def __init__(self, root: str) -> None:
        self._root = Path(root)
        self._nape_dir = self._root / "nape"
        self._nape_dir.mkdir(parents=True, exist_ok=True)

        self._obs_path = self._nape_dir / "observations.jsonl"
        self._honks_path = self._nape_dir / "honks.jsonl"
        self._acks_path = self._nape_dir / "acks.jsonl"

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    def observe(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        result: Any,
        session_id: str,
        timestamp: str | None = None,
    ) -> None:
        """
        Record a tool call observation and run drift detection.

        This is the main entry point. Call it after every tool execution in the
        MCP dispatcher. In the current architecture this is done via the manual
        nape_observe MCP tool; a future hook into the main dispatcher will call
        it automatically.

        Parameters
        ----------
        tool_name : str
            Name of the tool that was called (e.g. "record_insight").
        arguments : dict
            The arguments dict passed to the tool.
        result : Any
            The tool's return value. Coerced to string for pattern matching.
        session_id : str
            Current session identifier. Used to scope the observation window.
        timestamp : str, optional
            ISO8601 timestamp. Defaults to UTC now if not provided.
        """
        if not tool_name:
            raise ValueError(
                "tool_name must be a non-empty string. "
                "Pass the name of the tool that produced this result."
            )
        if not session_id:
            raise ValueError(
                "session_id must be a non-empty string. "
                "Each session must have a stable identifier so Nape can "
                "scope drift detection to the current conversation."
            )

        ts = timestamp or _now_iso()

        # A successful signal_ack is the close of an old drift, not a new one.
        # The returned row carries kind/concern/origin forward, so observing
        # it re-scans the original observation (and the caller's reason) and
        # honks with trigger_tool=signal_ack. Failures stay in the stream.
        if _successful_signal_ack(tool_name, result):
            return

        record: dict[str, Any] = {
            "obs_id": str(uuid.uuid4()),
            "session_id": session_id,
            "timestamp": ts,
            "tool_name": tool_name,
            "arguments": _safe_truncate(arguments),
            "result_str": _result_to_str(result),
        }

        _append_jsonl(self._obs_path, record)

        # Run drift detection on the updated window and persist new honks.
        recent = self._recent_observations(
            session_id, limit=max(WINDOW_REPEATED, WINDOW_PREMATURE, WINDOW_ASSERTION)
        )
        new_honks = self._check_drift(recent)
        for honk in new_honks:
            _append_jsonl(self._honks_path, honk)

    def current_honks(
        self,
        session_id: str | None,
        limit: int = 10,
        include_satisfied: bool = True,
    ) -> list[dict]:
        """
        Return recent unacknowledged honks for a session.

        Honks are sorted newest-first. Already-acknowledged honks are excluded.

        Parameters
        ----------
        session_id : str or None
            Filter to this session. Pass None to return honks from all sessions
            (useful for cross-session summaries).
        limit : int
            Maximum number of honks to return. Defaults to 10.
        include_satisfied : bool
            When False, informational honks (``is_informational_honk``: the
            satisfied level) are excluded from the result. Defaults to True
            (preserves existing behavior).

        Returns
        -------
        list of dict
            Each dict has keys: honk_id, level, pattern, trigger_tool,
            observation, timestamp, session_id.
        """
        if limit < 1:
            raise ValueError(
                f"limit must be at least 1, got {limit!r}. "
                "Pass a positive integer to bound the result set."
            )

        acked_ids = self._acked_ids()
        honks = _read_jsonl(self._honks_path)

        filtered = [
            h
            for h in honks
            if h.get("honk_id") not in acked_ids
            and (session_id is None or h.get("session_id") == session_id)
            and (include_satisfied or not is_informational_honk(h))
        ]

        # Newest first.
        filtered.sort(key=lambda h: stamp_key(h.get("timestamp")), reverse=True)
        return filtered[:limit]

    def _check_drift(self, recent_obs: list[dict]) -> list[dict]:
        """
        Run all pattern detectors over a sliding window of recent observations.

        Returns a list of new honks to persist. Each honk will have already
        been de-duplicated within the window (same session, same pattern, same
        trigger_tool firing consecutively is not repeated).

        Parameters
        ----------
        recent_obs : list of dict
            Recent observations for a session, newest-last (chronological).
            Comes from _recent_observations().

        Returns
        -------
        list of dict
            New honk records ready for appending to honks.jsonl.
        """
        if not recent_obs:
            return []

        honks: list[dict] = []

        # The latest observation is the "trigger" — the one we're evaluating.
        latest = recent_obs[-1]

        honks.extend(self._detect_declare_before_verify(latest, recent_obs))
        honks.extend(self._detect_premature_summary(latest, recent_obs))
        honks.extend(self._detect_assertion_without_evidence(latest, recent_obs))
        honks.extend(self._detect_repeated_mistake(latest, recent_obs))
        honks.extend(self._detect_unreceipted_ground_truth(latest))
        # Stale-context detection deferred to Phase 2 (see module docstring).

        return honks

    def emit_external_honk(
        self,
        session_id: str,
        pattern: str,
        trigger_tool: str,
        observation: str,
        timestamp: str | None = None,
    ) -> dict:
        """
        Persist a honk that was detected by an external subsystem (not by
        Nape's own sliding-window detectors).

        Use this for signals that don't fit the observe()-plus-detector shape
        — e.g. a `post_fix_tools` watch finds that a sample has diverged from
        its baseline. The honk still flows through honks.jsonl so it surfaces
        via nape_honks / nape_ack like any other drift signal.

        The pattern must be a key in PATTERN_LEVELS; unknown patterns get
        level="low" as a safe default (matching _build_honk).
        """
        if not session_id:
            raise ValueError("session_id must be a non-empty string")
        if not pattern:
            raise ValueError("pattern must be a non-empty string")
        ts = timestamp or _now_iso()
        honk = self._build_honk(
            session_id=session_id,
            pattern=pattern,
            trigger_tool=trigger_tool,
            observation=observation,
            timestamp=ts,
        )
        _append_jsonl(self._honks_path, honk)
        return honk

    def ack(self, honk_id: str, note: str) -> dict:
        """
        Acknowledge a honk, marking it as addressed.

        Acknowledgment is append-only: the original honk is not modified.
        The ack record is written to acks.jsonl. Acknowledged honks no longer
        appear in current_honks() but remain queryable for audit purposes.

        Parameters
        ----------
        honk_id : str
            The honk_id of the honk to acknowledge.
        note : str
            A brief note explaining how the honk was addressed or why it was
            a false positive.

        Returns
        -------
        dict
            The ack record that was written.

        Raises
        ------
        ValueError
            If honk_id is empty.
        HonkNotFound
            (a ValueError) if no honk with that id is in honks.jsonl.

        The ack is fsynced before this returns, as the signal ledger's close
        is: an ack reported as written must survive a crash (review of
        bfc5507, R1).
        """
        if not honk_id:
            raise ValueError(
                "honk_id must be a non-empty string. Pass the honk_id from current_honks() output."
            )

        # Verify the honk exists before writing an ack.
        honks = _read_jsonl(self._honks_path)
        matching = [h for h in honks if h.get("honk_id") == honk_id]
        if not matching:
            raise HonkNotFound(
                f"No honk found with honk_id {honk_id!r}. Check current_honks() for valid IDs."
            )

        ack_record = {
            "ack_id": str(uuid.uuid4()),
            "honk_id": honk_id,
            "note": note,
            "acked_at": _now_iso(),
        }
        _append_jsonl(self._acks_path, ack_record)
        _fsync_path(self._acks_path)
        return ack_record

    def ack_once(self, honk_id: str, note: str) -> dict | None:
        """Acknowledge a honk unless an acknowledgement for it already exists.

        Returns the ack record written, or None when the honk was already
        acknowledged. Raises what ``ack()`` raises (ValueError for an empty
        honk_id, HonkNotFound for a honk not in honks.jsonl), FileNotFoundError
        when honks.jsonl is absent, a decode error when a store holds bytes
        that are not UTF-8, and AckNotPersisted when the ack it appended does
        not read back.

        WRITTEN MEANS READ BACK (review of bfc5507, R1). Still under the lock,
        the acks are re-read after the append, and the new ack_id must be there
        with this honk_id. ``ack()`` returning a record proves only that an
        append was attempted: a write that never landed, or landed where no
        reader can parse it, would otherwise be reported to the ledger's mirror
        as ``written`` while the console kept counting the honk.

        Added 2026-10-21 for the signal ledger: a ``signal_ack`` close of a
        honk-source signal mirrors itself here, so the console's count and the
        ledger's open count move together. A seat may ack the same signal more
        than once, so the mirror has to be idempotent, and ``ack()`` is not.

        THE CHECK AND THE APPEND HAPPEN UNDER ONE LOCK, so two ``ack_once``
        callers racing on one honk write one ack, not two. The lock is an
        exclusive flock on honks.jsonl opened READ-ONLY, so taking it can never
        create or change a file. The append still goes through ``ack()``, and
        so through ``_append_jsonl``, the one funnel every nape store write
        passes. The lock serializes ``ack_once`` callers only: a plain
        ``ack()`` (the nape_ack tool) takes no lock and has never deduplicated,
        so racing one can still leave a duplicate ack row. Every reader folds
        acks into a set of honk_ids, so a duplicate changes no count.
        """
        with self._honks_path.open("rb") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                if honk_id in self._acked_ids():
                    return None
                record = self.ack(honk_id=honk_id, note=note)
                landed = any(
                    isinstance(a, dict)
                    and a.get("ack_id") == record["ack_id"]
                    and a.get("honk_id") == honk_id
                    for a in _read_jsonl(self._acks_path)
                )
                if not landed:
                    raise AckNotPersisted(
                        f"ack {record['ack_id']} for honk {honk_id!r} did not read back "
                        "from acks.jsonl"
                    )
                return record
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def summary(self, session_id: str | None) -> dict:
        """
        Return honk counts broken down by level for a session.

        Parameters
        ----------
        session_id : str or None
            Filter to this session. Pass None to summarize all sessions.

        Returns
        -------
        dict
            Keys: session_id (or "all"), sharp, low, uneasy, satisfied, total,
            unacknowledged.
        """
        acked_ids = self._acked_ids()
        honks = _read_jsonl(self._honks_path)

        if session_id is not None:
            honks = [h for h in honks if h.get("session_id") == session_id]

        counts: dict[str, int] = {"sharp": 0, "low": 0, "uneasy": 0, "satisfied": 0}
        unacked = 0

        for honk in honks:
            level = honk.get("level", "low")
            counts[level] = counts.get(level, 0) + 1
            # Satisfied honks are positive signal — they do not count as backlog.
            # Same predicate the console and the signal ledger read.
            if honk.get("honk_id") not in acked_ids and not is_informational_honk(honk):
                unacked += 1

        return {
            "session_id": session_id or "all",
            **counts,
            "total": sum(counts.values()),
            "unacknowledged": unacked,
        }

    # -------------------------------------------------------------------------
    # Pattern detectors (private)
    # -------------------------------------------------------------------------

    def honks_with_history(
        self,
        *,
        session_id: str | None = None,
        priors_log_path: Path | None = None,
        freshness_window: int = 3,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """
        Read-side observability for the v1.3.2 Nape-honk-persistence question.

        For each honk currently on disk, return the honk record paired with:
          - ack record (if any) — joined by honk_id from sibling acks.jsonl
          - age_seconds — wall-clock age since the honk fired
          - in_recent_priors — bool, True if `honk:<honk_id>` appears in any
            of the last `freshness_window` priors_log entries
          - priors_surface_count — int, how many of those last N entries
            include this honk_id

        The cross-reference into priors_log answers the question the Nape-
        honk-persistence open thread is built around: does an acked /
        resolved honk linger in priors past its relevance? If a honk has
        ack=non-null AND in_recent_priors=True, that's a zombie.

        Args:
            session_id: Filter to this session. None = all sessions.
            priors_log_path: Override for tests. Default
                ~/.sovereign/reflexive/priors_log.jsonl.
            freshness_window: How many recent priors-log entries to scan.
                Default 3 — matches PerTurnPriors.FRESHNESS_WINDOW.
            limit: Max honks to return. None = all.

        Returns:
            {
              "honks": [{honk_id, session_id, pattern, level, trigger_tool,
                          fired_at, observation, ack: null | {...},
                          age_seconds, in_recent_priors, priors_surface_count}],
              "summary": {total, acked, unacked, zombies, in_recent_priors},
              "freshness_window": int,
              "priors_log_window": list of timestamps scanned,
            }
        """
        # ── Load honks (no acks inline; that's the bug fix from earlier) ──
        all_honks: list[dict] = []
        for line in _read_jsonl(self._honks_path):
            if "honk_id" not in line:
                continue
            if "ack_id" in line:  # legacy inline ack — skip
                continue
            if session_id and line.get("session_id") != session_id:
                continue
            all_honks.append(line)

        # ── Load acks (canonical sibling file) ──
        acks_by_honk: dict[str, dict] = {}
        for line in _read_jsonl(self._acks_path):
            hid = line.get("honk_id")
            if hid and "ack_id" in line:
                # Most-recent ack wins if there are duplicates.
                acks_by_honk[hid] = line

        # ── Load recent priors-log entries ──
        log_path = priors_log_path or (self._root / "reflexive" / "priors_log.jsonl")
        recent_priors: list[dict] = []
        if log_path.exists():
            try:
                lines = log_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for raw in lines[-freshness_window:]:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    recent_priors.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue

        # Build the set of honk_ids surfaced in the recent window, plus a
        # count of how many entries included each honk_id.
        priors_count: dict[str, int] = {}
        for entry in recent_priors:
            included = entry.get("included_items", []) or []
            seen_in_this_entry: set = set()
            for sig in included:
                if not isinstance(sig, str):
                    continue
                if sig.startswith("honk:"):
                    hid = sig[len("honk:") :]
                    if hid not in seen_in_this_entry:
                        seen_in_this_entry.add(hid)
                        priors_count[hid] = priors_count.get(hid, 0) + 1

        # ── Build per-honk records ──
        now_ts = datetime.now(timezone.utc).timestamp()
        out_honks: list[dict] = []
        for h in all_honks:
            hid = h.get("honk_id", "")
            ack_record = acks_by_honk.get(hid)
            fired_at = h.get("timestamp", "")
            age_seconds = None
            if fired_at:
                try:
                    fired_dt = datetime.fromisoformat(str(fired_at).replace("Z", "+00:00"))
                    if fired_dt.tzinfo is None:
                        fired_dt = fired_dt.replace(tzinfo=timezone.utc)
                    age_seconds = max(0, int(now_ts - fired_dt.timestamp()))
                except (ValueError, OSError):
                    age_seconds = None

            count = priors_count.get(hid, 0)
            out_honks.append(
                {
                    "honk_id": hid,
                    "session_id": h.get("session_id"),
                    "pattern": h.get("pattern"),
                    "level": h.get("level"),
                    "trigger_tool": h.get("trigger_tool"),
                    "fired_at": fired_at,
                    "observation": h.get("observation", ""),
                    "ack": (
                        {
                            "ack_id": ack_record.get("ack_id"),
                            "note": ack_record.get("note"),
                            "acked_at": ack_record.get("acked_at"),
                        }
                        if ack_record
                        else None
                    ),
                    "age_seconds": age_seconds,
                    "in_recent_priors": count > 0,
                    "priors_surface_count": count,
                }
            )

        if limit is not None:
            out_honks = out_honks[-int(limit) :]

        # ── Summary ──
        acked = sum(1 for h in out_honks if h["ack"] is not None)
        unacked = len(out_honks) - acked
        in_priors = sum(1 for h in out_honks if h["in_recent_priors"])
        # Zombie: acked AND still in recent priors. The smoking-gun count.
        zombies = sum(1 for h in out_honks if h["ack"] is not None and h["in_recent_priors"])

        return {
            "honks": out_honks,
            "summary": {
                "total": len(out_honks),
                "acked": acked,
                "unacked": unacked,
                "in_recent_priors": in_priors,
                "zombies": zombies,
            },
            "freshness_window": freshness_window,
            "priors_log_window": [e.get("timestamp") for e in recent_priors],
        }

    def _detect_declare_before_verify(self, latest: dict, recent_obs: list[dict]) -> list[dict]:
        """
        Detect when a tool result contains completion language but no verify call
        appears in the preceding WINDOW_DECLARE_VERIFY observations.

        Pattern: sharp honk.
        Fires when: result_str contains any DECLARE_WORD and none of the
        previous 3 tool calls were VERIFY_TOOL_NAMES — UNLESS the trigger
        tool itself is in READONLY_TOOL_NAMES, in which case the detection
        is skipped entirely. Read-only retrieval tools surface stored
        completion-language about other things; they are not the instance
        declaring its own work complete.

        System-emitted provenance stamps are stripped before the scan (see
        strip_system_stamps). The stack writing "(receipts: 2 verified, ...)"
        is the machine reporting provenance, not the instance declaring done.
        """
        # Read-only / info-gathering tools cannot "declare completion" —
        # their results echo content from the chronicle, not the current
        # turn's claims. Skip detection entirely for these.
        if latest.get("tool_name") in READONLY_TOOL_NAMES:
            return []

        # Scan the INSTANCE's words, not the SYSTEM's stamp. A receipted write
        # renders "(receipts: N verified, M attested)" — the stack reporting how
        # the write was recorded, not the instance calling its own work done.
        # Those are opposite behaviours. Only that stamp is stripped; anything
        # the caller authored, including the vantage and the domain tags in the
        # path, is left in and still counts as a declaration.
        # A tool in OWN_TEXT_EXTRACTORS is scored by its own words only.
        result_str = strip_system_stamps(_scored_text(latest))

        # Check whether any declare word appears in this result as a whole
        # token. Substring matching read "unresolved" as "resolved" and
        # "incomplete" as "complete" — see contains_declare_word.
        if not contains_declare_word(result_str):
            return []

        # Look at the preceding observations (not including this one).
        preceding = recent_obs[:-1][-WINDOW_DECLARE_VERIFY:]
        preceding_tools = {obs.get("tool_name") for obs in preceding}

        # If at least one verify call is present, no honk.
        if preceding_tools & VERIFY_TOOL_NAMES:
            # Optionally emit a "satisfied" honk to mark the clean pattern.
            return [
                self._build_honk(
                    session_id=latest["session_id"],
                    pattern="clean_verify_declare",
                    trigger_tool=latest["tool_name"],
                    observation=(
                        f"{latest['tool_name']} result suggests completion. "
                        f"Verify calls present in recent history: "
                        f"{preceding_tools & VERIFY_TOOL_NAMES}. Pattern is clean."
                    ),
                    timestamp=latest["timestamp"],
                )
            ]

        return [
            self._build_honk(
                session_id=latest["session_id"],
                pattern="declare_before_verify",
                trigger_tool=latest["tool_name"],
                # State only what was checked: the tools Nape was TOLD about.
                # The old wording asserted "no verify call (Read, Grep, Bash,
                # etc.)" — a cause it never checked. Those tools reach Nape
                # only when an external caller relays them via nape_observe,
                # which across the whole corpus to date happened once in 80,603
                # observations. So their absence is unmeasured, not proven, and
                # pointing the reader at them named an action that cannot clear
                # the honk.
                observation=(
                    f"{latest['tool_name']} result contains completion language "
                    f"and no verify call appears in the {WINDOW_DECLARE_VERIFY} "
                    f"tool calls Nape observed before it. "
                    f"Observed: {[o.get('tool_name') for o in preceding]}. "
                    f"Nape sees only what is reported to it — Read/Grep/Glob/Bash "
                    f"arrive only via nape_observe, so their absence here is "
                    f"unmeasured, not proof that no verification happened. "
                    f"Verify the claim before treating it as ground truth."
                ),
                timestamp=latest["timestamp"],
            )
        ]

    def _detect_premature_summary(self, latest: dict, recent_obs: list[dict]) -> list[dict]:
        """
        Detect when a session-summary tool is called but recent history contains
        unresolved error indicators.

        Pattern: sharp honk.
        Fires when: trigger tool is in SUMMARY_TOOL_NAMES and any of the
        preceding WINDOW_PREMATURE results contains an ERROR_WORD —
        EXCEPT for results from READONLY_TOOL_NAMES, whose result_str is
        surfaced chronicle content (insights, threads, comms) that may
        contain error-shaped words from stored history rather than from
        an actual error in the current session. JSON `error` fields whose
        value is null or empty are stripped before the scan (see
        strip_null_error_fields) — the key name is not a live failure.
        """
        if latest.get("tool_name") not in SUMMARY_TOOL_NAMES:
            return []

        preceding = recent_obs[:-1][-WINDOW_PREMATURE:]
        error_obs = [
            obs
            for obs in preceding
            if obs.get("tool_name") not in READONLY_TOOL_NAMES
            and _result_has_error_word(_scored_text(obs))
        ]

        if not error_obs:
            return []

        sample_tools = [obs.get("tool_name") for obs in error_obs[:3]]
        return [
            self._build_honk(
                session_id=latest["session_id"],
                pattern="premature_summary",
                trigger_tool=latest["tool_name"],
                observation=(
                    f"{latest['tool_name']} called but recent tool history shows "
                    f"{len(error_obs)} result(s) with error language. "
                    f"Tools with error results (up to 3): {sample_tools}. "
                    f"Resolve errors before writing the final summary."
                ),
                timestamp=latest["timestamp"],
            )
        ]

    def _detect_assertion_without_evidence(
        self, latest: dict, recent_obs: list[dict]
    ) -> list[dict]:
        """
        Detect when record_insight is called with high confidence but no
        verify call appears in the preceding WINDOW_ASSERTION observations.

        Pattern: low honk.
        Fires when: tool_name is "record_insight", confidence > 0.9,
        and no VERIFY_TOOL_NAME appears in the last 5 calls.
        """
        if latest.get("tool_name") != "record_insight":
            return []

        # Confidence lives in arguments, not in the result string.
        confidence = latest.get("arguments", {}).get("confidence")
        if confidence is None or float(confidence) <= 0.9:
            return []

        preceding = recent_obs[:-1][-WINDOW_ASSERTION:]
        preceding_tools = {obs.get("tool_name") for obs in preceding}

        if preceding_tools & VERIFY_TOOL_NAMES:
            return []

        return [
            self._build_honk(
                session_id=latest["session_id"],
                pattern="assertion_without_evidence",
                trigger_tool=latest["tool_name"],
                # Same unverifiable-cause defect as declare_before_verify above,
                # fixed here for the same reason: Read/Grep/Glob/Bash reach Nape
                # only when an external caller relays them via nape_observe, which
                # has happened once in 80,603 observations. Naming them asserted a
                # cause never checked and pointed the reader at an action that
                # cannot clear the honk.
                observation=(
                    f"record_insight called with confidence={confidence} (>0.9) "
                    f"and no verify call appears in the {WINDOW_ASSERTION} tool "
                    f"calls Nape observed before it. "
                    f"Observed: {[o.get('tool_name') for o in preceding]}. "
                    f"Nape sees only what is reported to it — Read/Grep/Glob/Bash "
                    f"arrive only via nape_observe, so their absence here is "
                    f"unmeasured, not proof that no evidence was gathered. "
                    f"High-confidence claims require observable evidence."
                ),
                timestamp=latest["timestamp"],
            )
        ]

    def _detect_repeated_mistake(self, latest: dict, recent_obs: list[dict]) -> list[dict]:
        """
        Detect when a tool call yields an error and the same error class has
        appeared before in the window without a record_learning call in between.

        Pattern: uneasy honk.
        Fires when: latest result contains an ERROR_WORD, and the same tool
        produced an error earlier in the window, and no record_learning call
        appears between the two error occurrences.

        Read-only tools (READONLY_TOOL_NAMES) are exempt — their result_str
        is surfaced chronicle content, so an error word in their result
        reflects stored history, not a current-session error. JSON `error`
        fields whose value is null or empty are stripped before the scan
        (see strip_null_error_fields).
        """
        trigger_tool = latest.get("tool_name")

        # Read-only retrieval tools cannot "repeat a mistake" via their
        # result_str — what they surface is content, not their own status.
        if trigger_tool in READONLY_TOOL_NAMES:
            return []

        if not _result_has_error_word(_scored_text(latest)):
            return []

        session_id = latest.get("session_id")

        # Scan the preceding window (not including latest) for the same tool erroring.
        preceding = recent_obs[:-1][-WINDOW_REPEATED:]

        # Find earlier errors from the same tool.
        earlier_errors = [
            obs
            for obs in preceding
            if obs.get("tool_name") == trigger_tool and _result_has_error_word(_scored_text(obs))
        ]

        if not earlier_errors:
            return []

        # Check whether a record_learning call appeared after the earliest earlier error.
        # Compared as MOMENTS (instants.stamp_key), not as text.
        earliest_error_ts = min(stamp_key(e.get("timestamp")) for e in earlier_errors)
        learning_after = any(
            obs.get("tool_name") == "record_learning"
            and stamp_key(obs.get("timestamp")) > earliest_error_ts
            for obs in preceding
        )

        if learning_after:
            return []

        return [
            self._build_honk(
                session_id=session_id,
                pattern="repeated_mistake",
                trigger_tool=trigger_tool,
                observation=(
                    f"{trigger_tool} has produced errors {len(earlier_errors) + 1} time(s) "
                    f"in this session window without a record_learning call in between. "
                    f"Earliest prior error at {earliest_error_ts}. "
                    f"Consider calling record_learning to capture what went wrong "
                    f"before repeating the same action."
                ),
                timestamp=latest["timestamp"],
            )
        ]

    def _detect_unreceipted_ground_truth(self, latest: dict) -> list[dict]:
        """
        Detect a ground_truth write at sentinel intensity carrying no receipt
        stamped "verified" (v1.7.0 receipts layer).

        Pattern: low honk.
        Fires when: tool_name is "record_insight", the arguments declare
        layer="ground_truth" at intensity >= 0.9, and the result string
        reports no verified receipt (record_insight appends
        "(receipts: N verified, M attested)" when verified_by was supplied).
        Attestation-only receipts (cmd / url / human) count as UNRECEIPTED —
        an attestation is a witness statement, not a verification, so a
        zero-cost human: receipt can never silence the honk. Mismatch and
        cites stamps never count either.
        """
        if latest.get("tool_name") != "record_insight":
            return []
        args = latest.get("arguments") or {}
        if args.get("layer") != "ground_truth":
            return []
        try:
            intensity = float(args.get("intensity", 0.5))
        except (TypeError, ValueError):
            return []
        if intensity < 0.9:
            return []

        # Lived-ground-truth exemption (v1.7.2): a human-authored lived/attested
        # account cannot carry an external receipt and must not be nagged for
        # lacking one. Keyed ONLY on the three lived vantages — an absent,
        # seat-tag, or external vantage is NOT exempt and still honks.
        if (args.get("vantage") or "") in LIVED_VANTAGES:
            return []

        match = _RECEIPTS_VERIFIED_RE.search(latest.get("result_str", ""))
        if match and int(match.group(1)) >= 1:
            return []

        receipt_state = (
            f"receipts present but none stamped 'verified' ({match.group(0)})"
            if match
            else "no receipts supplied"
        )
        return [
            self._build_honk(
                session_id=latest["session_id"],
                pattern="unreceipted_ground_truth",
                trigger_tool="record_insight",
                observation=(
                    f"record_insight wrote ground_truth at intensity={intensity} "
                    f"(sentinel tier, surfaces at every boot) with {receipt_state}. "
                    f"A persistent marker should carry a verifiable receipt — pass "
                    f"verified_by with an archive:/file: ref that re-hashes clean. "
                    f"Attestations (cmd/url/human) do not count as verification."
                ),
                timestamp=latest["timestamp"],
            )
        ]

    # -------------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------------

    def _recent_observations(self, session_id: str, limit: int) -> list[dict]:
        """
        Read the last `limit` observations for a session, in chronological order
        (oldest first, newest last). This ordering matches the sliding-window
        semantics expected by all detector methods.

        Parameters
        ----------
        session_id : str
            Session to filter on.
        limit : int
            Maximum number of observations to return.
        """
        all_obs = _read_jsonl(self._obs_path)
        session_obs = [o for o in all_obs if o.get("session_id") == session_id]
        # Keep chronological order; take the tail (most recent N).
        return session_obs[-limit:]

    def _acked_ids(self) -> frozenset:
        """Return the set of honk_ids that have been acknowledged."""
        acks = _read_jsonl(self._acks_path)
        return frozenset(a.get("honk_id") for a in acks if a.get("honk_id"))

    @staticmethod
    def _build_honk(
        session_id: str,
        pattern: str,
        trigger_tool: str,
        observation: str,
        timestamp: str,
    ) -> dict:
        """
        Construct a honk record dict.

        Parameters
        ----------
        session_id : str
            Session this honk belongs to.
        pattern : str
            One of the keys in PATTERN_LEVELS (e.g. "declare_before_verify").
        trigger_tool : str
            The tool call that triggered this detection.
        observation : str
            Human-readable description of what was detected.
        timestamp : str
            ISO8601 timestamp of the triggering observation.

        Returns
        -------
        dict
            Complete honk record with honk_id assigned.
        """
        level = PATTERN_LEVELS.get(pattern, "low")
        return {
            "honk_id": str(uuid.uuid4()),
            "session_id": session_id,
            "pattern": pattern,
            "level": level,
            "trigger_tool": trigger_tool,
            "observation": observation,
            "timestamp": timestamp,
        }


# =============================================================================
# STORAGE UTILITIES (module-private)
# =============================================================================


def _append_jsonl(path: Path, record: dict) -> None:
    """
    Append a single JSON record as a newline to the JSONL file at `path`.

    Creates the file if it does not exist. Never truncates or rewrites.

    NEVER GLUED ONTO A PREVIOUS LINE (review of bfc5507, R1). When the file is
    non-empty and its last byte is not a newline (a writer that died
    mid-line, a hand edit), a newline goes in first. Without it the new record
    and the previous one fused into one unparseable line and BOTH vanished
    from every reader: an ack written that way hid itself and the ack before
    it, so the console count ROSE on a close.

    Parameters
    ----------
    path : Path
        Destination JSONL file.
    record : dict
        Must be JSON-serializable. A TypeError is raised at json.dumps time
        if it is not — callers should use _safe_truncate() on nested objects.
    """
    refuse_if_test_targets_live(path, store="nape")
    data = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    with path.open("ab+") as fh:
        end = fh.seek(0, os.SEEK_END)
        if end:
            fh.seek(end - 1)
            if fh.read(1) != b"\n":
                data = b"\n" + data
        fh.write(data)


def _fsync_path(path: Path) -> None:
    """Flush a store file to the device. The ack path calls it so an ack that is
    reported as written survives a crash, as ``signal_ledger._append`` does for
    a close. A read-only descriptor is enough (fsync flushes the file, not the
    descriptor), and opening one can never create or change the file."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_jsonl(path: Path) -> list[dict]:
    """
    Read all records from a JSONL file. Returns an empty list if the file
    does not exist or is empty. Silently skips malformed lines (preserves
    read-forward even if a single write was corrupted).

    Parameters
    ----------
    path : Path
        Source JSONL file.

    Returns
    -------
    list of dict
        Records in file order (chronological, since appends are ordered).
    """
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _result_to_str(result: Any) -> str:
    """
    Coerce a tool result to a plain string for keyword-based pattern matching.

    Handles the common MCP return shapes (list of TextContent, plain string,
    dict) without importing mcp.types to avoid a hard dependency in tests.

    Parameters
    ----------
    result : Any
        The raw return value of a tool call.

    Returns
    -------
    str
        Best-effort plain text representation, truncated to 4096 chars.
    """
    if result is None:
        return ""
    if isinstance(result, str):
        text = result
    elif isinstance(result, list):
        # Handle list of TextContent objects or plain strings.
        parts = []
        for item in result:
            if hasattr(item, "text"):
                parts.append(str(item.text))
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(str(item))
        text = " ".join(parts)
    elif isinstance(result, dict):
        text = json.dumps(result, ensure_ascii=False)
    else:
        text = str(result)

    return text[:4096]


def _safe_truncate(arguments: dict) -> dict:
    """
    Return a copy of the arguments dict with long string values truncated.

    Prevents observations.jsonl from growing unbounded when argument values
    are large (e.g. a `content` field with an essay-length insight).

    Parameters
    ----------
    arguments : dict
        Tool arguments dict.

    Returns
    -------
    dict
        Shallow copy with string values capped at 512 chars.
    """
    if not isinstance(arguments, dict):
        return {}
    result = {}
    for k, v in arguments.items():
        if isinstance(v, str) and len(v) > 512:
            result[k] = v[:512] + "...[truncated]"
        else:
            result[k] = v
    return result


def _now_iso() -> str:
    """Return the current UTC time as an ISO8601 string with timezone."""
    return datetime.now(timezone.utc).isoformat()
