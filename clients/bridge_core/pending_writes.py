from __future__ import annotations

"""
Substrate-agnostic pending write queue.

Ring 2 tool calls from any substrate (Grok, future) never touch the Stack
directly. They create a proposal under the substrate's pending_writes_dir.
Anthony reviews and approves. Approval and commit are separate steps.

Proposal is not memory.
Approval is not commitment.
External substrate write intent is not Stack truth.
"""

import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sovereign_stack.atomic_io import replace_file_atomically
from sovereign_stack.stack_time import record_stamp
from sovereign_stack.handoff import NON_IDENTIFYING_CONSUMERS

from .audit import AuditEvent, append_audit_event
from .context import BridgeContext
from .hash_chain import get_last_audit_hash, hash_pending_write, verify_chain
from .risk import RiskLevel, risk_classify

logger = logging.getLogger(__name__)


@dataclass
class Proposal:
    proposal_id: str
    timestamp: str
    source_instance: str
    session_id: str
    substrate: str

    tool: str
    arguments: dict[str, Any]
    commit_target: str

    proposed_layer: str
    has_receipt: bool
    receipt_urls: list[str]

    risk_level: str
    risk_reasons: list[str]

    compass_check_result: str | None
    compass_check_rationale: str | None

    status: str = "pending"
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    revision_notes: str | None = None
    commit_result: dict | None = None

    # Who ORDERED the commit (record honesty, 2026-12-01): the name given to
    # commit_pending_write, checked by _require_reviewer. Set only when a live
    # commit writes the proposal (committed or commit_failed); a dry run
    # returns it on the in-memory proposal and saves nothing. Left OUT of
    # to_dict while None, so a proposal hashed before this field existed
    # hashes the same, and in _MUTABLE so setting it never reads as tampering.
    # A proposal committed before this build has no such key: its orderer is
    # not recorded, and nothing is filled in for it.
    committed_by: str | None = None

    # Set only on proposals created via the text-relay path (bridge submit-text).
    # SSE-path proposals leave this None. Field is included in audit_hash, so it
    # is tamper-evident — but it is never mutated after creation.
    relay_attribution: dict | None = None

    prev_hash: str | None = None
    audit_hash: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        if d.get("committed_by") is None:
            d.pop("committed_by", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Proposal":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class ValidationError(Exception):
    pass


def validate_pending_write(ctx: BridgeContext, proposal: Proposal) -> list[str]:
    """Validate a proposal against policy. Returns errors (empty = valid)."""
    errors: list[str] = []

    if not proposal.source_instance:
        errors.append("source_instance is required")

    if proposal.tool not in ctx.commit_targets:
        errors.append(f"tool '{proposal.tool}' is not in Ring 2 — cannot propose")

    valid_layers = {"hypothesis", "reflection", "ground_truth"}
    if proposal.proposed_layer not in valid_layers:
        errors.append(f"proposed_layer must be one of {valid_layers}")

    if proposal.proposed_layer == "ground_truth" and not proposal.has_receipt:
        errors.append(
            "ground_truth layer requires at least one receipt_url — "
            "policy: max_confidence_without_receipt = 0.70"
        )

    # ABSENCE IS DECIDED BY normalize_compass, NOT BY RAW TRUTHINESS.
    # bool("   ") is True, so a whitespace string satisfied this gate while
    # normalize_compass("   ") returns None (absent) and compass_create_error
    # returns None (nothing to complain about) — the two halves disagreed and
    # the write went through. A blank string is the cheapest possible way to
    # claim you ran the compass without running it, and it was the one spelling
    # the 2026-08-28 hardening did not cover.
    from bridge_core.target_risk import normalize_compass

    if (
        proposal.risk_level == RiskLevel.CRITICAL
        and normalize_compass(proposal.compass_check_result) is None
    ):
        errors.append(
            "CRITICAL risk proposals require a compass_check_result — "
            "call compass_check before proposing"
        )

    # REFERENTIAL VALIDATION — a target that does not exist is a factual defect,
    # not a risk judgement, so it is refused outright rather than escalated.
    # e1939a23's message_id matched nothing anywhere and was accepted.
    try:
        from bridge_core.target_risk import referential_errors

        errors.extend(referential_errors(proposal.tool, proposal.arguments))
    except Exception as exc:  # noqa: BLE001
        errors.append(
            f"referential check could not run ({type(exc).__name__}) — refusing rather than assuming the target exists"
        )

    # DOMAIN-LABEL VALIDATION — the 2026-08-28 commit_failed specimen. A "/" in
    # a domain validated clean here, was approved by a human, and then died at
    # commit as a bare ENOENT, because upstream turns that argument into a
    # shard filename. Refused at PROPOSAL time now, in the vocabulary of the
    # mistake rather than of a syscall, while the proposer can still fix it.
    # Same rules as the storage-side gate, deliberately: a looser gate here
    # lets the class through again, a tighter one refuses writes the Stack
    # would have taken.
    try:
        from bridge_core.target_risk import domain_label_errors

        errors.extend(domain_label_errors(proposal.tool, proposal.arguments))
    except Exception as exc:  # noqa: BLE001
        errors.append(
            f"domain-label check could not run ({type(exc).__name__}) — refusing rather "
            "than filing a label that may not be addressable"
        )

    # ONE normalisation function, imported by both substrates, so the enum lives
    # in exactly one place. Refuses PAUSE, refuses any unrecognised value, and
    # refuses a canonical meaning in a non-canonical spelling — so anything that
    # reaches storage is exact and the commit gates cannot be evaded by casing.
    from bridge_core.target_risk import compass_create_error

    _compass_err = compass_create_error(proposal.compass_check_result)
    if _compass_err:
        errors.append(_compass_err)

    return errors


def create_pending_write(
    ctx: BridgeContext,
    tool_name: str,
    args: dict,
    source_instance: str,
    receipts: list[str] | None = None,
    session_id: str | None = None,
    compass_check_result: str | None = None,
    compass_check_rationale: str | None = None,
    relay_attribution: dict | None = None,
    dry_run: bool = False,
) -> Proposal:
    """Create a Ring 2 write proposal under the substrate's pending_writes_dir."""
    ctx.pending_writes_dir.mkdir(parents=True, exist_ok=True)

    receipts = receipts or []
    proposed_layer = args.get("layer", "hypothesis")
    has_receipt = bool(receipts or args.get("receipt_url"))

    # Pass the compass value EXPLICITLY. pop_bridge_metadata has already stripped
    # it from `args`, so classifying without it stored risk_level="low" for an
    # exact-spelled WITNESS — commit still blocked (the compass check is
    # independent of risk_level), but the proposal rendered GREEN/LOW in
    # `bridge list-pending`: the same visual profile as e1939a23, the write this
    # whole guard exists to stop. The interceptor computed CRITICAL correctly and
    # then discarded it, because create_pending_write recomputes independently.
    risk_level, risk_reasons = risk_classify(
        tool_name, args, compass_check_result=compass_check_result
    )

    prev_hash = get_last_audit_hash(ctx)
    proposal_id = str(uuid.uuid4())
    # ONE MOMENT, TWO SPELLINGS (Local Time Law, part 3; 2026-12-02): the
    # stored timestamp is the owner's local time with its offset; the file
    # name below keeps the UTC digits it always had (the queue lists by name).
    moment = datetime.now(timezone.utc)
    now = moment.isoformat()

    proposal = Proposal(
        proposal_id=proposal_id,
        timestamp=record_stamp(moment),
        source_instance=source_instance,
        session_id=session_id or "unknown",
        substrate=ctx.substrate,
        tool=tool_name,
        arguments=args,
        commit_target=ctx.commit_targets.get(tool_name, tool_name),
        proposed_layer=proposed_layer,
        has_receipt=has_receipt,
        receipt_urls=receipts,
        risk_level=risk_level.value,
        risk_reasons=risk_reasons,
        compass_check_result=compass_check_result,
        compass_check_rationale=compass_check_rationale,
        status="pending",
        relay_attribution=relay_attribution,
        prev_hash=prev_hash,
        audit_hash="",
    )

    errors = validate_pending_write(ctx, proposal)
    if errors:
        append_audit_event(
            ctx,
            AuditEvent.VALIDATION_FAILED,
            proposal_id=proposal_id,
            actor=source_instance,
            details={"errors": errors, "tool": tool_name},
        )
        raise ValidationError(
            f"Proposal validation failed for '{tool_name}':\n"
            + "\n".join(f"  - {e}" for e in errors)
        )

    d = proposal.to_dict()
    proposal.audit_hash = hash_pending_write(d, prev_hash)
    d["audit_hash"] = proposal.audit_hash

    if not dry_run:
        filename = (
            now.replace(":", "-").replace("+", "Z")[:19] + f"_{tool_name}_{proposal_id[:8]}.json"
        )
        proposal_path = ctx.pending_writes_dir / filename
        proposal_path.write_text(json.dumps(d, indent=2, default=str))

        append_audit_event(
            ctx,
            AuditEvent.PROPOSAL_CREATED,
            proposal_id=proposal_id,
            actor=source_instance,
            details={
                "tool": tool_name,
                "risk_level": risk_level.value,
                "proposed_layer": proposed_layer,
                "file": str(proposal_path),
            },
        )
        append_audit_event(
            ctx,
            AuditEvent.VALIDATION_PASSED,
            proposal_id=proposal_id,
            actor="bridge",
            details={"tool": tool_name},
        )

        logger.info(
            "Proposal[%s] created: %s | tool=%s risk=%s layer=%s",
            ctx.substrate,
            proposal_id,
            tool_name,
            risk_level.value,
            proposed_layer,
        )

    return proposal


def _load_proposal(ctx: BridgeContext, proposal_id: str) -> tuple[Proposal, Path]:
    """Find and load a proposal file by id prefix or full id."""
    ctx.pending_writes_dir.mkdir(parents=True, exist_ok=True)
    matches = list(ctx.pending_writes_dir.glob(f"*{proposal_id[:8]}*.json"))
    if not matches:
        raise FileNotFoundError(f"No proposal found for id: {proposal_id}")
    if len(matches) > 1:
        exact = [p for p in matches if proposal_id in p.stem]
        if len(exact) == 1:
            matches = exact
        else:
            raise FileNotFoundError(
                f"Ambiguous proposal id '{proposal_id}' — {len(matches)} matches"
            )
    path = matches[0]
    return Proposal.from_dict(json.loads(path.read_text())), path


def _save_proposal(proposal: Proposal, path: Path) -> None:
    # A reviewed proposal rewrites its own file: swap it in whole, so a crash
    # mid-write leaves the queue entry as it was, never emptied.
    replace_file_atomically(path, json.dumps(proposal.to_dict(), indent=2, default=str))


def _require_reviewer(name: str | None, param: str) -> str:
    """
    Reviewer identity is an ASSERTION, never a default.

    This used to be `approved_by: str = "Anthony"`. Any automated caller that
    omitted the name was stamped with the human's — nine smoke-test fixtures in
    the live openai queue read `reviewed_by: Anthony`, reviewed under a
    millisecond after filing, and the console rendered them as a human review
    with no sign the stamp was synthetic. A default identity is a fail-open:
    the record reports a human decision that never happened.

    Callers must name the reviewer. Empty and whitespace-only are refused too —
    a blank string is the same lie with less confidence.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            f"{param} is required and must be a non-empty reviewer identity — "
            "reviewer identity is asserted by the caller, never defaulted. "
            "Automated callers must name themselves (e.g. 'smoke-test', "
            "'grok-bridge-drain'), not inherit a human's name."
        )
    return name.strip()


def _names_nobody(cleaned: str) -> bool:
    """True when a stripped name is one of the house's placeholder words.
    THE ONE CHECK, against THE ONE LIST (handoff.NON_IDENTIFYING_CONSUMERS,
    imported, never copied), compared after lower as
    handoff._validate_reader_identity does. Used by approve, reject, retry
    (both drains, through _require_named_reviewer) and by a commit
    (_require_orderer)."""
    return cleaned.lower() in NON_IDENTIFYING_CONSUMERS


def _require_named_reviewer(name: str | None, param: str) -> str:
    """Approve, reject and retry: _require_reviewer's rule, then the same
    placeholder words a commit refuses ("unknown", "test" and the rest of
    handoff.NON_IDENTIFYING_CONSUMERS). The owner's ruling of 2026-12-01: they
    refuse the same names a commit refuses, with the same list. The openai
    drain imports this function, so there is one check in one place.
    Raises ValueError before anything is read or written; returns the
    stripped name."""
    cleaned = _require_reviewer(name, param)
    if _names_nobody(cleaned):
        raise ValueError(
            f"{param}={cleaned!r} does not name who reviewed the proposal — "
            "refusing before anything is read or written. Pass the reviewer's "
            "own name."
        )
    return cleaned


# The old fixed actor of every commit event. Refused as an orderer: a commit
# "ordered by bridge" is the unnamed state committed_by ends. Set by HQ on
# 2026-12-01; when given, the commit is refused before anything is read or
# written. Commit only: it is not a placeholder word, and review accepts it.
_UNNAMED_COMMIT_ACTOR = "bridge"


def _require_orderer(name: str | None) -> str:
    """The name of whoever orders a commit: approve's rule (_require_reviewer),
    the house's placeholder words (_names_nobody, the same check approve,
    reject and retry make) and, for a COMMIT ONLY, the old fixed actor
    "bridge". Needs-revision keeps _require_reviewer exactly. Raises
    ValueError; returns the stripped name."""
    cleaned = _require_reviewer(name, "committed_by")
    if _names_nobody(cleaned) or cleaned.lower() == _UNNAMED_COMMIT_ACTOR:
        raise ValueError(
            f"committed_by={cleaned!r} does not name who ordered the commit — "
            "refusing before anything is read or written. Pass the orderer's "
            "own name."
        )
    return cleaned


def approve_pending_write(
    ctx: BridgeContext,
    proposal_id: str,
    *,
    approved_by: str,
) -> Proposal:
    """Mark a pending proposal as approved. Approval is not commitment."""
    approved_by = _require_named_reviewer(approved_by, "approved_by")
    proposal, path = _load_proposal(ctx, proposal_id)
    if proposal.status != "pending":
        raise ValueError(
            f"Cannot approve proposal in status '{proposal.status}' — must be 'pending'"
        )
    proposal.status = "approved"
    proposal.reviewed_by = approved_by
    proposal.reviewed_at = record_stamp(datetime.now(timezone.utc))
    _save_proposal(proposal, path)
    append_audit_event(
        ctx,
        AuditEvent.APPROVED,
        proposal_id=proposal.proposal_id,
        actor=approved_by,
        details={"tool": proposal.tool, "risk_level": proposal.risk_level},
    )
    logger.info("Proposal[%s] approved: %s by %s", ctx.substrate, proposal.proposal_id, approved_by)
    return proposal


def _precondition_check(ctx: BridgeContext, proposal: Proposal) -> list[str]:
    """Run all pre-commit guards. Returns blocking reasons (empty = safe)."""
    errors: list[str] = []
    allowed_targets = frozenset(ctx.commit_targets.values())

    if proposal.status != "approved":
        errors.append(f"status is '{proposal.status}', not 'approved'")
    if proposal.status == "committed":
        errors.append("proposal has already been committed")
    if proposal.commit_target not in allowed_targets:
        errors.append(f"commit_target '{proposal.commit_target}' is not a Ring 2 allowed target")
    if proposal.risk_level == RiskLevel.CRITICAL and proposal.compass_check_result != "PROCEED":
        errors.append(
            "CRITICAL risk proposals require compass_check_result='PROCEED' before commit"
        )
    if proposal.proposed_layer == "ground_truth" and not proposal.has_receipt:
        errors.append("ground_truth layer requires a receipt — cannot commit without one")

    # TARGET-AWARE COMMIT GUARDS. Computed FRESH here and never written back:
    # risk_level sits outside _MUTABLE and reclassifying a stored proposal in
    # place would break its audit hash chain. Computing at commit is also what
    # gates the proposals filed BEFORE target-risk existed — 249 of them, of
    # which the worst carried risk_level=low.
    try:
        from bridge_core.target_risk import (
            referential_errors as _ref_errors,
            target_escalation_reasons as _target_reasons,
        )

        errors.extend(_ref_errors(proposal.tool, proposal.arguments))
        _esc = _target_reasons(proposal.tool, proposal.arguments)
        if _esc and proposal.compass_check_result != "PROCEED":
            errors.append(
                "target-aware escalation to CRITICAL requires compass_check_result="
                "'PROCEED' before commit — " + "; ".join(_esc)
            )
    except Exception as exc:  # noqa: BLE001
        errors.append(
            f"target-aware commit guard could not run ({type(exc).__name__}) — "
            "refusing rather than committing an unchecked write"
        )

    # WITNESS is the compass's HARD deny. It was handled nowhere in this codebase
    # — it appeared once, in a comment on a type annotation — so PAUSE blocked
    # and the stronger signal passed. A WITNESS proposal may be FILED (blocking
    # at create would make honest disclosure the expensive path) but must not
    # LAND until the compass has been re-run and returns PROCEED.
    # Re-checked at COMMIT against the STORED value, independent of what validate
    # did at create. Threat model: a proposal file edited on disk in between (the
    # audit-hash check below catches tampering, this catches the semantics), and
    # the 249 proposals filed before any of this existed. Before 2026-08-28 PAUSE
    # was checked ONLY at create, so a mangled-case PAUSE that slipped creation
    # was never caught again.
    from bridge_core.target_risk import compass_commit_block_reason

    _compass_block = compass_commit_block_reason(proposal.compass_check_result)
    if _compass_block:
        errors.append(_compass_block)

    # Verify creation-time fields haven't been tampered with
    _MUTABLE = {
        "status",
        "reviewed_by",
        "reviewed_at",
        "revision_notes",
        "commit_result",
        "committed_by",
        "audit_hash",
    }
    d = proposal.to_dict()
    creation_snapshot = {k: v for k, v in d.items() if k not in _MUTABLE}
    creation_snapshot["status"] = "pending"
    creation_snapshot["reviewed_by"] = None
    creation_snapshot["reviewed_at"] = None
    creation_snapshot["revision_notes"] = None
    creation_snapshot["commit_result"] = None
    recomputed = hash_pending_write(creation_snapshot, proposal.prev_hash)
    if recomputed != proposal.audit_hash:
        errors.append("proposal audit_hash mismatch — core fields may have been tampered with")

    return errors


# Stack commit targets whose inputSchema accepts source_instance.
#
# VERIFIED 2026-08-02 against src/sovereign_stack/server.py inputSchemas:
#   handoff        — properties: note, thread, source_instance
#   close_session  — properties: what_i_learned, what_surprised_me,
#                    what_to_pick_up, thread, source_instance
#
# record_insight JOINED THIS SET 2026-08-28, and the reason it was absent is
# worth keeping because it was correct at the time: "The Stack's tool handlers
# read only the named args they know; anything else is dropped SILENTLY, not
# rejected (documented on branch fix/tool-dispatch-unknown-key-rejection).
# Injecting source_instance into a record_insight body would vanish without an
# error — the same fail-open shape this module exists to close. For those targets
# the origin carrier is line-one self-naming in the content body."
#
# Both halves of that blocker are now gone. record_insight DECLARES
# source_instance and forwards it to storage, and the held branch's unknown-key
# guard is merged, so an unrecognised kwarg raises instead of vanishing. The
# line-one self-naming carve-out is retired with it: it was a convention, and
# conventions are unenforceable — two sessions wrote byte-identical author lines
# on 2026-08-28 and nothing in the record could tell them apart.
#
# What this buys: every Ring-2 proposal that commits — from Grok, from ChatGPT,
# from any future substrate — now carries the PROPOSING seat's identity into the
# chronicle instead of landing anonymous under the drain operator's session.
PROVENANCE_PASSTHROUGH_TARGETS: frozenset[str] = frozenset(
    # record_open_thread JOINED 2026-12-02 (version 2, Task 11): it has
    # declared and stored source_instance since 2026-08-28, and a drained
    # thread landed with no author because this set did not name it.
    {"handoff", "close_session", "record_insight", "record_open_thread"}
)

# Commit targets whose LIVE Stack inputSchema declares `verified_by`.
#
# Measured against list_tools() on 2026-08-30: record_insight declares it;
# record_learning, close_session, record_open_thread and comms_acknowledge do
# NOT. handoff has declared it since 2026-12-02 (version 2, Task 12). The distinction is load-bearing — translating
# receipt_url into verified_by for a target that does not declare it would
# swap one _reject_unknown_params rejection for another and look like a fix
# while changing nothing. Where verified_by is not accepted, receipt_url is
# dropped instead (it has already done its bridge-side job by then: has_receipt
# and the ground_truth gate are evaluated at proposal time, not at commit).
# handoff JOINED 2026-12-02 (version 2, Task 12): it now declares verified_by
# and checks it at write exactly as record_insight does.
VERIFIED_BY_TARGETS: frozenset[str] = frozenset({"record_insight", "handoff"})

# Commit targets whose LIVE Stack inputSchema declares `original_timestamp`.
#
# THE SAME DISTINCTION VERIFIED_BY_TARGETS EXISTS FOR, and it is not decorative:
# since `_reject_unknown_params`, forwarding a parameter a target does not
# declare turns EVERY commit carrying it into a hard Stack-side error. A
# too-wide set here would swap one silent defect for a loud one on handoff and
# close_session, which declare no such field.
#
# handoff / close_session / comms_acknowledge / thread_touch / self_model /
# store_compaction_summary / reflection_ack are deliberately absent.
ORIGINAL_TIMESTAMP_TARGETS: frozenset[str] = frozenset(
    {"record_insight", "record_learning", "record_open_thread"}
)

# Commit targets on which the Stack only WARNS about an argument it does not
# declare, each with that target's LIVE inputSchema property names, in
# declaration order (design D7, thread 0804046c; Review Focus 5 of the
# next-phase plan 1). EMPTY TODAY, AND THAT IS THE SCREEN DOING ITS JOB.
#
# D7 refuses an unknown argument on a write, govern or handoff tool and lets
# every other tool run without it, naming it in the envelope. A commit target
# on that second path would COMMIT a drained proposal with the key dropped: the
# write lands without part of what the proposal asked for, and the only trace
# is a warning inside the stored stack response. The drain screens such a
# target itself, BEFORE the POST, and records commit_failed, so nothing is
# written and a retry has nothing to write twice. A target the Stack refuses
# itself is deliberately absent: its refusal is the record there, with hints
# this screen cannot give.
#
# thread_touch (intent communicate) and self_model (orient) were the two such
# targets until plan 1's final fix wave, which made the Stack refuse an unknown
# argument on both by name (server._REFUSE_UNKNOWN_ARGUMENT_TOOLS; final review
# I-2, option (b)), so both left this screen, as the test that holds it to the
# Stack's warn-path targets requires. The mechanism stays for the next one.
#
# A declaration of what the remote schema accepts, so duplicated per substrate
# (openai_bridge/pending_writes.py) and held equal to the Stack's list_tools()
# and to that copy by tests/test_unknown_params_write_tools.py, and to its twin
# by the duplicated-declaration meta-pin in
# tests/test_ring2_post_v121_regressions.py. A commit target the Stack starts
# only warning on fails those tests until both copies name it.
ARGUMENT_SCREEN_TARGETS: dict[str, tuple[str, ...]] = {}


def undeclared_argument_refusal(
    commit_target: str,
    commit_args: dict[str, Any],
    screened: dict[str, tuple[str, ...]],
) -> str | None:
    """The drain's refusal of ``commit_args`` for ``commit_target``, or None.

    ``screened`` is the calling substrate's ARGUMENT_SCREEN_TARGETS. A target it
    does not name returns None, because the Stack answers those itself. The text
    begins as the Stack's own refusal does, "unknown argument(s): <names>;
    accepted: <names>" (unknown names in the caller's order, accepted ones in
    declaration order), and then says that the drain refused it, and why.
    """
    accepted = screened.get(commit_target)
    if accepted is None:
        return None
    unknown = [key for key in commit_args if key not in accepted]
    if not unknown:
        return None
    return (
        f"unknown argument(s): {', '.join(unknown)}; "
        f"accepted: {', '.join(accepted) or '(none)'}; "
        "refused by the drain before the POST, because the Stack only warns on an "
        f"unknown {commit_target} argument and would write the rest (design D7)"
    )


def build_commit_arguments(ctx: BridgeContext, proposal: Proposal) -> dict[str, Any]:
    """
    Build the exact ``arguments`` dict forwarded to the Stack REST call.

    This is the single assembly point for the commit request body, so the
    dry-run review surface and the live call cannot diverge.

    Substrate provenance: the proposal ENVELOPE carries source_instance and
    session_id (popped out of the tool args by dispatch.pop_bridge_metadata
    at proposal time). Before this function existed, only proposal.arguments
    was forwarded — so the Stack handler defaulted source_instance to
    "unknown" and stamped the DRAIN OPERATOR's live spiral session (live
    specimen 2026-08-03T00:36Z: six Grok proposals drained via
    ``cli --source=grok``; both handoffs landed as source_instance='unknown'
    under the HQ seat's session id).

    The PROPOSAL's identity travels. The drain operator's never does.

    proposal.session_id does NOT travel for handoff/close_session: their
    Stack inputSchemas expose no session parameter (server.py stamps its own
    spiral_state.session_id server-side), so there is nothing to inject it
    into — a made-up kwarg would be silently dropped. It stays in the
    proposal envelope and audit trail, which remain the record of the
    proposer's session identity.
    """
    commit_args = dict(proposal.arguments)

    # Bridge → Stack layer translation
    if "layer" in commit_args:
        commit_args["layer"] = ctx.layer_translation.get(commit_args["layer"], commit_args["layer"])

    # Provenance passthrough — envelope wins over anything already in the
    # args dict (a proposal file is reviewable state; the envelope's
    # source_instance is what the identity gate established at proposal time).
    if proposal.commit_target in PROVENANCE_PASSTHROUGH_TARGETS:
        commit_args["source_instance"] = proposal.source_instance

    # receipt_url → verified_by (or dropped).
    #
    # receipt_url is advertised in all three bridges' propose_insight schemas and
    # is load-bearing bridge-side (has_receipt; the ground_truth-requires-receipt
    # gate). It is NOT a declared record_insight parameter — so since fd73258's
    # _reject_unknown_params (server.py) EVERY commit carrying one raises on the
    # Stack, the bridge answers HTTP 200 with {"ok": false}, and before the guard
    # in commit_pending_write the proposal was stamped "committed" regardless.
    # A schema advertising a parameter its commit target rejects is a fail-open
    # by construction: the caller is invited to supply it and told it worked.
    #
    # TRANSLATED, not merely stripped, where the target accepts verified_by:
    # "url" is a RECEIPT_KIND and provenance.py stamps url receipts "attested"
    # (no live fetch at write), so the evidence survives as provenance instead of
    # being dropped on the floor — a ground_truth claim landing WITHOUT the
    # receipt that justified it is the outcome this whole gate exists to prevent.
    receipt_url = commit_args.pop("receipt_url", None)
    if receipt_url and proposal.commit_target in VERIFIED_BY_TARGETS:
        receipts = list(commit_args.get("verified_by") or [])
        if not any(
            isinstance(r, dict) and r.get("kind") == "url" and r.get("ref") == receipt_url
            for r in receipts
        ):
            receipts.append({"kind": "url", "ref": receipt_url})
        commit_args["verified_by"] = receipts

    # FILING TIME -> AUTHORSHIP TIME. A proposal is written at one moment and
    # drained at another, and the gap is routinely days: the 2026-05-25/27 test
    # proposals are still pending, and the Grok/GPT pause acknowledgements sat
    # a full day in their queues before anyone drained them. Committed bare,
    # every one of those lands in the chronicle under the DRAIN operator's
    # clock — the substrate-provenance bug one axis over, where the proposer's
    # identity travelled and their moment did not.
    #
    # Per Anthony's 2026-06-19 ruling the Stack sets `timestamp` to this value
    # and keeps the real write instant as `occurred_at`, so a reader who knows
    # nothing about either field still finds the entry on the day it was
    # written. The proposal's own value WINS if it supplied one: an explicit
    # authorship time from the proposer is better evidence than the envelope's
    # filing stamp, which is only the best available proxy.
    if (
        proposal.commit_target in ORIGINAL_TIMESTAMP_TARGETS
        and proposal.timestamp
        and not commit_args.get("original_timestamp")
    ):
        commit_args["original_timestamp"] = proposal.timestamp

    # proposal_id DELIBERATELY DOES NOT TRAVEL, and this comment is the record
    # of why rather than an oversight: no Ring-2 commit target declares it, and
    # `_reject_unknown_params` (server.py) derives its allowlist from the LIVE
    # tool registry — so injecting it would make every drained proposal fail on
    # the Stack with "unknown parameter 'proposal_id'". It is not droppable
    # either: the storage layer's `**metadata` would keep it, but the MCP
    # dispatch never reaches that with an undeclared key. The proposal id
    # remains addressable through the audit trail and the proposal file, which
    # is where a reader looks for it. Closing this properly means DECLARING
    # proposal_id on the record_* schemas — a Stack-side change, not a bridge
    # one, and out of scope here.

    return commit_args


def _record_commit_failure(
    ctx: BridgeContext,
    proposal: Proposal,
    path: Path,
    error: str,
    stack_response: dict | None,
    committed_by: str,
) -> Proposal:
    """Record a live commit that did not land, and return the proposal.

    Status commit_failed, the error on the proposal, a COMMIT_FAILED audit
    event, and the chain verified after it. ``stack_response`` is the Stack's
    answer when it refused the POST, or None when the drain refused before
    posting (ARGUMENT_SCREEN_TARGETS); the record then says ``posted: False``
    rather than carry a response nobody sent.
    """
    posted = stack_response is not None
    proposal.status = "commit_failed"
    proposal.committed_by = committed_by
    proposal.commit_result = {
        "live": True,
        "committed": False,
        "commit_target": proposal.commit_target,
        "error": error,
        **({"stack_response": stack_response} if posted else {"posted": False}),
        "failed_at": record_stamp(datetime.now(timezone.utc)),
    }
    _save_proposal(proposal, path)
    append_audit_event(
        ctx,
        AuditEvent.COMMIT_FAILED,
        proposal_id=proposal.proposal_id,
        actor=committed_by,
        details={
            "tool": proposal.tool,
            "commit_target": proposal.commit_target,
            "live": True,
            "error": error,
            **({} if posted else {"posted": False}),
        },
    )
    # The chain must be verified on THIS branch too. A failed commit still
    # appended an audit event, so it can still break the chain — and an
    # early return that skips verification is how a break goes unnoticed
    # precisely in the run where something already went wrong.
    ok, msg = verify_chain(ctx)
    if not ok:
        logger.error("CHAIN BROKEN after failed commit: %s", msg)
        append_audit_event(
            ctx,
            AuditEvent.CHAIN_BROKEN,
            proposal_id=proposal.proposal_id,
            actor=committed_by,
            details={"message": msg, "after": "commit_failed"},
        )

    logger.error(
        "Proposal[%s] %s: %s → %s — NOT committed",
        ctx.substrate,
        "REJECTED by Stack" if posted else "REFUSED by the drain before the POST",
        proposal.proposal_id,
        error,
    )
    return proposal


def commit_pending_write(
    ctx: BridgeContext,
    proposal_id: str,
    live: bool = False,
    *,
    committed_by: str,
) -> Proposal:
    """
    Execute an approved proposal against the Stack.

    live=False: dry-run, returns proposal with would_call info, no Stack write.
    live=True: runs precondition checks, calls Stack via bridge REST, writes result.

    External substrates cannot trigger live=True — only Anthony's terminal can.
    """
    # The orderer's name (_require_orderer: approve's rule plus the commit-only
    # refusals), checked BEFORE anything is read or written. Nothing else about who may commit
    # changes here: no tier, scope, approval path or status besides "a name
    # is given".
    committed_by = _require_orderer(committed_by)
    proposal, path = _load_proposal(ctx, proposal_id)

    errors = _precondition_check(ctx, proposal)
    if errors:
        raise ValueError("Pre-commit checks failed:\n" + "\n".join(f"  • {e}" for e in errors))

    commit_args = build_commit_arguments(ctx, proposal)

    # THE DRAIN'S OWN SCREEN (ARGUMENT_SCREEN_TARGETS), decided from the stored
    # proposal alone: before the dry run returns, so the review surface says
    # what the live call will do, and before the token, which a refusal never
    # needs.
    refusal = undeclared_argument_refusal(
        proposal.commit_target, commit_args, ARGUMENT_SCREEN_TARGETS
    )

    if not live:
        # Returned on the in-memory proposal only: a dry run saves nothing, and
        # a committed_by on a proposal that was never committed would be false.
        proposal.committed_by = committed_by
        proposal.commit_result = {
            "mocked": False,
            "live": False,
            "would_call": proposal.commit_target,
            # The dry run shows the body a live commit would actually send
            # (layer translated, provenance injected) — a review surface that
            # differs from the wire is how 'unknown' authorship shipped.
            "with_arguments": commit_args,
        }
        if refusal:
            proposal.commit_result["would_refuse"] = refusal
        return proposal

    if refusal:
        return _record_commit_failure(ctx, proposal, path, refusal, None, committed_by)

    # Live commit
    token = os.environ.get(ctx.bridge_rest_token_env, "")
    if not token:
        raise RuntimeError(f"{ctx.bridge_rest_token_env} not set — cannot commit without auth")

    try:
        response = httpx.post(
            f"{ctx.bridge_rest_url}/api/call",
            json={"tool": proposal.commit_target, "arguments": commit_args},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=30.0,
        )
        response.raise_for_status()
        stack_result = response.json()
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"Stack returned {e.response.status_code}: {e.response.text}") from e
    except httpx.RequestError as e:
        raise RuntimeError(f"Could not reach bridge at {ctx.bridge_rest_url}: {e}") from e

    # FAIL CLOSED ON A WRITE THE STACK REJECTED.
    #
    # The bridge answers HTTP 200 with {"ok": false, "error": ...} when the Stack
    # handler raises (sovereign-bridge/bridge.py:355-357). raise_for_status()
    # reads only the status line, sees 200, and is satisfied — so the old code
    # went straight to status="committed" on a write that never landed. That is
    # the write-side fail-open closed in 41e2045, reopened one layer up in the
    # drain path: a proposal file, an audit event and a CLI report all saying
    # "committed" about nothing.
    #
    # `ok` must be EXPLICITLY PRESENT AND FALSY. Absence is not failure — tool
    # envelopes that omit the key would otherwise become permanently
    # uncommittable, which would be a fail-CLOSED bug of our own making.
    if isinstance(stack_result, dict) and "ok" in stack_result and not stack_result["ok"]:
        stack_error = stack_result.get("error") or "Stack rejected the write (ok=false)"
        return _record_commit_failure(ctx, proposal, path, stack_error, stack_result, committed_by)

    proposal.status = "committed"
    proposal.committed_by = committed_by
    proposal.commit_result = {
        "live": True,
        "commit_target": proposal.commit_target,
        "stack_response": stack_result,
        "committed_at": record_stamp(datetime.now(timezone.utc)),
    }
    _save_proposal(proposal, path)
    append_audit_event(
        ctx,
        AuditEvent.COMMITTED,
        proposal_id=proposal.proposal_id,
        actor=committed_by,
        details={
            "tool": proposal.tool,
            "commit_target": proposal.commit_target,
            "live": True,
        },
    )

    ok, msg = verify_chain(ctx)
    if not ok:
        logger.error("CHAIN BROKEN after commit: %s", msg)
        append_audit_event(
            ctx,
            AuditEvent.CHAIN_BROKEN,
            proposal_id=proposal.proposal_id,
            actor=committed_by,
            details={"message": msg},
        )

    logger.info(
        "Proposal[%s] committed (LIVE): %s → %s",
        ctx.substrate,
        proposal.proposal_id,
        proposal.commit_target,
    )
    return proposal


def retry_pending_write(
    ctx: BridgeContext,
    proposal_id: str,
    *,
    actor: str,
) -> Proposal:
    """Re-arm a commit_failed proposal for one more commit attempt.

    status="commit_failed" STAYS (HQ's call, 2026-08-30: audit honesty over
    retryability) — a write the Stack rejected must never read as committed.
    But _precondition_check requires status == "approved", so without this
    command the only route back was hand-editing the proposal JSON.

    THAT EDIT IS THE HAZARD THIS FUNCTION EXISTS TO REMOVE, and not for the
    reason it first appears: `status` and `commit_result` are both in _MUTABLE,
    so a hand-edit does NOT break the proposal's audit_hash — it passes every
    check silently and leaves NO audit event. A retried write would be
    indistinguishable from one that was never rejected. The transition is
    recorded here instead, with the prior error attached.

    reviewed_by is deliberately NOT overwritten. The original approver's
    identity is provenance; who re-armed it is a different fact and rides on the
    audit event's actor. commit_result IS cleared, because a stale failure
    displayed beside status="approved" reads as a live failure — the full prior
    result is preserved in the audit event.
    """
    # ca11e4c's shared guard, not a second hand-rolled copy: re-arming a
    # rejected write is a review action, so it answers to the same rule as
    # approve/reject — identity asserted, never defaulted, blank and the
    # placeholder words refused before any status mutation or audit write
    # (the owner's ruling of 2026-12-01).
    actor = _require_named_reviewer(actor, "actor")
    proposal, path = _load_proposal(ctx, proposal_id)
    if proposal.status != "commit_failed":
        raise ValueError(
            f"Cannot retry proposal in status '{proposal.status}' — only "
            "'commit_failed' proposals can be re-armed"
        )

    prior = dict(proposal.commit_result or {})
    prior_error = prior.get("error", "(no error recorded)")

    prior_committed_by = proposal.committed_by
    proposal.status = "approved"
    proposal.commit_result = None
    # Cleared for the same reason commit_result is: a stale orderer beside
    # status "approved" reads as a live one. The prior orderer is kept in the
    # audit event below.
    proposal.committed_by = None
    _save_proposal(proposal, path)
    append_audit_event(
        ctx,
        AuditEvent.RETRY_ARMED,
        proposal_id=proposal.proposal_id,
        actor=actor,
        details={
            "tool": proposal.tool,
            "commit_target": proposal.commit_target,
            "prior_error": prior_error,
            "prior_commit_result": prior,
            "prior_committed_by": prior_committed_by,
        },
    )
    logger.info(
        "Proposal[%s] re-armed after failed commit: %s by %s (prior error: %s)",
        ctx.substrate,
        proposal.proposal_id,
        actor,
        prior_error,
    )
    return proposal


# Reject-edge state machine, spelled out rather than inlined, because the whole
# defect this closes was an edge that existed nowhere on purpose and nowhere in
# writing either.
_REJECTABLE_STATUSES = ("pending", "needs_revision")
# `approved` is revocable ONLY behind the explicit flag. `committed` is on
# NEITHER list at any privilege level: the write is already in the chronicle,
# and a queue that says "rejected" over a chronicle that says "written" is a
# worse record than no edge at all.
_REVOCABLE_STATUSES = (*_REJECTABLE_STATUSES, "approved")


def _reject_refusal_message(status: str, revoke_approval: bool) -> str:
    """The refusal text. The historical wording is preserved verbatim as the
    prefix — callers and operators recognise it — with a pointer appended only
    where a pointer actually helps."""
    msg = f"Cannot reject proposal in status '{status}'"
    if status == "approved" and not revoke_approval:
        msg += (
            " — an approval is a human decision and is not withdrawn by default. "
            "Pass --revoke-approval (with --by and --reason) to revoke it deliberately."
        )
    elif status == "committed":
        msg += (
            " — a committed proposal's write is already in the chronicle and cannot be "
            "un-written from the queue. Supersede the chronicle entry on the Stack instead."
        )
    return msg


def reject_pending_write(
    ctx: BridgeContext,
    proposal_id: str,
    reason: str,
    *,
    rejected_by: str,
    revoke_approval: bool = False,
) -> Proposal:
    """Mark a pending, needs_revision — or, with ``revoke_approval``, an
    APPROVED — proposal as rejected.

    THE MISSING EDGE. The only transitions out of `approved` were `committed`
    and `commit_failed`: an approval, once given, could not be taken back. Nine
    approved-never-committed test proposals ("Test: does the membrane hold?",
    2026-05-25/27) have therefore sat in the queue with no exit, and
    ``reject`` answered "Cannot reject proposal in status 'approved'".

    THE FLAG IS THE GATE, and it is deliberately not a default. Un-approving is
    a governance act on a human's decision, not a queue-tidying convenience —
    it must be typed on purpose. Default ``reject`` keeps refusing an approved
    proposal with the same error it always gave, now with a pointer to the flag
    so the next person does not have to go read this function.

    ``committed`` IS NEVER REVOCABLE, flag or not. That write is already in the
    chronicle; marking its proposal "rejected" would make the queue disagree
    with the record, and nothing here can un-write a chronicle entry. The
    correction for a committed write is a supersession on the Stack.

    ``commit_result`` IS LEFT UNTOUCHED. It is the evidence of what actually
    happened at the Stack; a revocation must not edit that history.
    """
    rejected_by = _require_named_reviewer(rejected_by, "rejected_by")
    proposal, path = _load_proposal(ctx, proposal_id)
    allowed = _REVOCABLE_STATUSES if revoke_approval else _REJECTABLE_STATUSES
    if proposal.status not in allowed:
        raise ValueError(_reject_refusal_message(proposal.status, revoke_approval))
    # Captured BEFORE the assignments below overwrite them. These three fields
    # ARE the approval being revoked; losing them to the reject stamp would
    # leave a chain that cannot say who had approved this or when.
    prior_status = proposal.status
    prior_reviewed_by = proposal.reviewed_by
    prior_reviewed_at = proposal.reviewed_at
    proposal.status = "rejected"
    proposal.reviewed_by = rejected_by
    proposal.reviewed_at = record_stamp(datetime.now(timezone.utc))
    proposal.revision_notes = reason
    _save_proposal(proposal, path)
    if prior_status == "approved":
        append_audit_event(
            ctx,
            AuditEvent.APPROVAL_REVOKED,
            proposal_id=proposal.proposal_id,
            actor=rejected_by,
            details={
                "reason": reason,
                "tool": proposal.tool,
                "prior_status": prior_status,
                "prior_reviewed_by": prior_reviewed_by,
                "prior_reviewed_at": prior_reviewed_at,
                # Stated explicitly so a reader counting outcomes by event type
                # is not silently short one rejection.
                "resulting_status": "rejected",
            },
        )
        logger.info(
            "Proposal[%s] APPROVAL REVOKED: %s by %s (was approved by %s at %s) reason=%s",
            ctx.substrate,
            proposal.proposal_id,
            rejected_by,
            prior_reviewed_by,
            prior_reviewed_at,
            reason,
        )
        return proposal
    append_audit_event(
        ctx,
        AuditEvent.REJECTED,
        proposal_id=proposal.proposal_id,
        actor=rejected_by,
        details={"reason": reason, "tool": proposal.tool},
    )
    logger.info("Proposal[%s] rejected: %s reason=%s", ctx.substrate, proposal.proposal_id, reason)
    return proposal


def needs_revision_pending_write(
    ctx: BridgeContext,
    proposal_id: str,
    notes: str,
    *,
    actor: str,
) -> Proposal:
    """Send a proposal back for revision with notes."""
    actor = _require_reviewer(actor, "actor")
    proposal, path = _load_proposal(ctx, proposal_id)
    if proposal.status != "pending":
        raise ValueError(f"Cannot mark needs_revision for proposal in status '{proposal.status}'")
    proposal.status = "needs_revision"
    proposal.revision_notes = notes
    _save_proposal(proposal, path)
    append_audit_event(
        ctx,
        AuditEvent.NEEDS_REVISION,
        proposal_id=proposal.proposal_id,
        actor=actor,
        details={"notes": notes, "tool": proposal.tool},
    )
    logger.info("Proposal[%s] needs revision: %s", ctx.substrate, proposal.proposal_id)
    return proposal


def get_proposal_by_id(ctx: BridgeContext, proposal_id: str) -> dict:
    """
    Load a proposal by id (full UUID or 8-char prefix) and verify its audit hash.

    Returns a verification dict that is safe to return to read-only callers:
      - On missing proposal: {"found": False, "proposal_id": <id>, "error": "not_found"}
      - On success:          {"found": True, "proposal_id": ..., "tool": ...,
                              "status": ..., "substrate": ..., "timestamp": ...,
                              "risk_level": ..., "audit_hash": ...,
                              "chain_valid": bool, "error": None | "hash_mismatch"}

    chain_valid is True when the stored audit_hash matches the hash recomputed from
    the creation-time snapshot (mutable lifecycle fields restored to their initial
    values, matching the exact snapshot hashed in create_pending_write).
    """
    try:
        proposal, _path = _load_proposal(ctx, proposal_id)
    except FileNotFoundError:
        return {"found": False, "proposal_id": proposal_id, "error": "not_found"}

    # Reconstruct the creation-time snapshot: same field exclusions as
    # _precondition_check and create_pending_write use when computing audit_hash.
    # The hash covers all fields except audit_hash, with lifecycle mutables
    # restored to their creation-time values.
    _MUTABLE = {
        "status",
        "reviewed_by",
        "reviewed_at",
        "revision_notes",
        "commit_result",
        "committed_by",
        "audit_hash",
    }
    d = proposal.to_dict()
    creation_snapshot = {k: v for k, v in d.items() if k not in _MUTABLE}
    creation_snapshot["status"] = "pending"
    creation_snapshot["reviewed_by"] = None
    creation_snapshot["reviewed_at"] = None
    creation_snapshot["revision_notes"] = None
    creation_snapshot["commit_result"] = None

    recomputed = hash_pending_write(creation_snapshot, proposal.prev_hash)
    chain_valid = recomputed == proposal.audit_hash
    error = None if chain_valid else "hash_mismatch"

    return {
        "found": True,
        "proposal_id": proposal.proposal_id,
        "tool": proposal.tool,
        "status": proposal.status,
        "substrate": proposal.substrate,
        "timestamp": proposal.timestamp,
        "risk_level": proposal.risk_level,
        "audit_hash": proposal.audit_hash,
        "chain_valid": chain_valid,
        "error": error,
    }


def list_pending_writes(ctx: BridgeContext, status: str | None = None) -> list[dict]:
    """List proposals, optionally filtered by status. Returns summary dicts."""
    ctx.pending_writes_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for path in sorted(ctx.pending_writes_dir.glob("*.json")):
        try:
            d = json.loads(path.read_text())
            if status is None or d.get("status") == status:
                results.append(
                    {
                        "proposal_id": d.get("proposal_id"),
                        "timestamp": d.get("timestamp"),
                        "tool": d.get("tool"),
                        "source_instance": d.get("source_instance"),
                        "substrate": d.get("substrate", ctx.substrate),
                        "status": d.get("status"),
                        "risk_level": d.get("risk_level"),
                        "proposed_layer": d.get("proposed_layer"),
                        "file": path.name,
                    }
                )
        except (json.JSONDecodeError, OSError):
            logger.warning("Skipping unreadable proposal file: %s", path.name)
    return results
