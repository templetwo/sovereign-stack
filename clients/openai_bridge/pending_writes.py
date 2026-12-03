from __future__ import annotations

"""
Pending write queue for the OpenAI bridge.

Ring 2 tool calls from OpenAI never touch the Stack directly.
They create a proposal here. Anthony reviews and approves.
Approval and commit are separate steps.

Proposal is not memory.
Approval is not commitment.
OpenAI write intent is not Stack truth.
"""

import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sovereign_stack.atomic_io import replace_file_atomically
from sovereign_stack.stack_time import record_stamp
from sovereign_stack.provenance import default_sovereign_root

from .audit import AuditEvent, append_audit_event
from .hash_chain import get_last_audit_hash, hash_pending_write, verify_chain
from .risk import RiskLevel, risk_classify

logger = logging.getLogger(__name__)


def _resolve_pending_dir() -> Path:
    """The queue folder under the Stack's root, resolved NOW: SOVEREIGN_ROOT
    when set, else ~/.sovereign (provenance.default_sovereign_root, the rule
    the rest of the code uses). With SOVEREIGN_ROOT unset this is
    Path.home() / ".sovereign" / "openai_bridge" / "pending_writes", the
    exact path this module fixed at import before 2026-12-01."""
    return default_sovereign_root() / "openai_bridge" / "pending_writes"


# Kept as a module name because tests and the smoke test rebind it and other
# modules import it. Its import-time value is remembered by identity:
# _pending_dir() honours a rebound PENDING_DIR (a different object) and
# otherwise resolves afresh on every use, so the folder follows the Stack's
# root instead of the home this module first saw. A caller that READS
# PENDING_DIR gets the import-time value; call _pending_dir() for the folder
# in use.
PENDING_DIR = _resolve_pending_dir()
_PENDING_DIR_AT_IMPORT = PENDING_DIR


def _pending_dir() -> Path:
    """The queue folder in use now (see PENDING_DIR above)."""
    current = PENDING_DIR
    if current is not _PENDING_DIR_AT_IMPORT:
        return current
    return _resolve_pending_dir()


# Tools whose Ring 2 calls map to a specific underlying Stack tool.
# Used by commit (mocked in Phase 2) to record what would execute.
COMMIT_TARGETS: dict[str, str] = {
    "propose_insight": "record_insight",
    "propose_learning": "record_learning",
    "record_open_thread": "record_open_thread",
    "comms_acknowledge": "comms_acknowledge",
    "handoff": "handoff",
    "store_compaction_summary": "store_compaction_summary",
    "reflection_ack": "reflection_ack",
    "self_model": "self_model",
    "end_bridge_session": "close_session",
    "thread_touch": "thread_touch",
}


@dataclass
class Proposal:
    proposal_id: str
    timestamp: str
    source_instance: str
    session_id: str

    tool: str
    arguments: dict[str, Any]
    commit_target: str  # underlying Stack tool that would execute

    proposed_layer: str  # hypothesis | reflection | ground_truth
    has_receipt: bool
    receipt_urls: list[str]

    risk_level: str
    risk_reasons: list[str]

    compass_check_result: str | None  # PROCEED / PAUSE / WITNESS / None
    compass_check_rationale: str | None

    status: str = "pending"  # pending | approved | rejected | needs_revision | committed
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    revision_notes: str | None = None
    commit_result: dict | None = None  # populated after commit (mocked in Phase 2)

    # Who ORDERED the commit (record honesty, 2026-12-01): the name given to
    # commit_pending_write, checked by _require_reviewer. Set only when a live
    # commit writes the proposal (committed or commit_failed); a dry run
    # returns it on the in-memory proposal and saves nothing. Left OUT of
    # to_dict while None, so a proposal hashed before this field existed
    # hashes the same, and in _MUTABLE so setting it never reads as tampering.
    # A proposal committed before this build has no such key: its orderer is
    # not recorded, and nothing is filled in for it.
    committed_by: str | None = None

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


def validate_pending_write(proposal: Proposal) -> list[str]:
    """
    Validate a proposal against policy.

    Returns a list of validation errors. Empty list = valid.
    Does NOT raise — caller decides whether to reject or dry-run report.
    """
    errors: list[str] = []

    if not proposal.source_instance:
        errors.append("source_instance is required")

    if proposal.tool not in COMMIT_TARGETS:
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


# Commit targets whose live Stack inputSchema declares `verified_by` (measured
# against list_tools() 2026-08-30: record_insight declares it; record_learning,
# close_session, record_open_thread and comms_acknowledge do not; handoff has
# declared it since 2026-12-02).
# Mirrors bridge_core.pending_writes.VERIFIED_BY_TARGETS.
# handoff JOINED 2026-12-02 (version 2, Task 12): it now declares verified_by
# and checks it at write exactly as record_insight does.
VERIFIED_BY_TARGETS: frozenset[str] = frozenset({"record_insight", "handoff"})


def translate_receipt_url(args: dict, commit_target: str) -> dict:
    """Resolve `receipt_url` into `verified_by`, or drop it. Returns a new dict.

    receipt_url is advertised in this bridge's propose_insight schema and is
    load-bearing bridge-side (has_receipt; the ground_truth gate), but
    record_insight does not declare it — so since fd73258's
    _reject_unknown_params every commit carrying one is rejected by the Stack.
    TRANSLATED where the target accepts verified_by ("url" is a RECEIPT_KIND,
    stamped "attested" with no live fetch, so the evidence survives as
    provenance); DROPPED where it does not, because translating into an
    undeclared parameter would swap one rejection for another.

    APPLIED AT PROPOSAL TIME, not at commit. bridge_core does this inside
    build_commit_arguments, and doing the same here was the obvious symmetry —
    but it is not available: fix/arrival-surfaces-reachability introduces this
    module's build_commit_arguments in the same edit, and adding lines inside a
    function BOTH branches create is an unresolvable add/add conflict. Measured,
    not assumed: with these lines removed the merge is 0-conflict; with them
    present it is 3. Proposal time is upstream of every reader, so the stored
    proposal, `bridge show`, the dry-run preview and the wire all agree — which
    is the guarantee the fold was asked to provide.

    KNOWN GAP, stated rather than papered over: proposals ALREADY on disk
    carrying receipt_url are not rewritten (proposal.arguments is outside
    _MUTABLE, so normalising them on load would break their audit hash). They
    now fail LOUDLY as commit_failed instead of being laundered into
    "committed", which is the safe direction; they need re-proposing.
    """
    if "receipt_url" not in args:
        return args
    out = dict(args)
    receipt_url = out.pop("receipt_url", None)
    if receipt_url and commit_target in VERIFIED_BY_TARGETS:
        receipts = list(out.get("verified_by") or [])
        if not any(
            isinstance(r, dict) and r.get("kind") == "url" and r.get("ref") == receipt_url
            for r in receipts
        ):
            receipts.append({"kind": "url", "ref": receipt_url})
        out["verified_by"] = receipts
    return out


def create_pending_write(
    tool_name: str,
    args: dict,
    source_instance: str,
    receipts: list[str] | None = None,
    session_id: str | None = None,
    compass_check_result: str | None = None,
    compass_check_rationale: str | None = None,
    dry_run: bool = False,
) -> Proposal:
    """
    Create a Ring 2 write proposal.

    If dry_run=True: validates and returns the Proposal object without writing to disk.
    If validation fails: raises ValidationError (regardless of dry_run).

    The underlying Stack tool is never called. Only a proposal file is created.
    """
    _pending_dir().mkdir(parents=True, exist_ok=True)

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

    # Applied AFTER has_receipt and risk_classify have read the RAW args — both
    # key off receipt_url, and translating first would silently drop a
    # ground_truth proposal's receipt from the risk calculation.
    args = translate_receipt_url(args, COMMIT_TARGETS.get(tool_name, tool_name))

    prev_hash = get_last_audit_hash()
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
        tool=tool_name,
        arguments=args,
        commit_target=COMMIT_TARGETS.get(tool_name, tool_name),
        proposed_layer=proposed_layer,
        has_receipt=has_receipt,
        receipt_urls=receipts,
        risk_level=risk_level.value,
        risk_reasons=risk_reasons,
        compass_check_result=compass_check_result,
        compass_check_rationale=compass_check_rationale,
        status="pending",
        reviewed_by=None,
        reviewed_at=None,
        revision_notes=None,
        commit_result=None,
        prev_hash=prev_hash,
        audit_hash="",
    )

    errors = validate_pending_write(proposal)
    if errors:
        append_audit_event(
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
        proposal_path = _pending_dir() / filename
        proposal_path.write_text(json.dumps(d, indent=2, default=str))

        append_audit_event(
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
            AuditEvent.VALIDATION_PASSED,
            proposal_id=proposal_id,
            actor="bridge",
            details={"tool": tool_name},
        )

        logger.info(
            "Proposal created: %s | tool=%s risk=%s layer=%s",
            proposal_id,
            tool_name,
            risk_level.value,
            proposed_layer,
        )

    return proposal


def _load_proposal(proposal_id: str) -> tuple[Proposal, Path]:
    """Find and load a proposal file by its proposal_id prefix or full id."""
    _pending_dir().mkdir(parents=True, exist_ok=True)
    matches = list(_pending_dir().glob(f"*{proposal_id[:8]}*.json"))
    if not matches:
        raise FileNotFoundError(f"No proposal found for id: {proposal_id}")
    if len(matches) > 1:
        # Prefer exact match on full id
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
    d = proposal.to_dict()
    # A reviewed proposal rewrites its own file: swap it in whole, so a crash
    # mid-write leaves the queue entry as it was, never emptied.
    replace_file_atomically(path, json.dumps(d, indent=2, default=str))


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

    Deliberately duplicated from bridge_core.pending_writes rather than
    imported: this legacy module is self-contained by design (its own audit,
    hash_chain, risk, and PENDING_DIR), and a six-line guard does not justify
    coupling it to another package.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            f"{param} is required and must be a non-empty reviewer identity — "
            "reviewer identity is asserted by the caller, never defaulted. "
            "Automated callers must name themselves (e.g. 'smoke-test', "
            "'grok-bridge-drain'), not inherit a human's name."
        )
    return name.strip()


# Approve, reject and retry refuse the house's placeholder words, the same
# names a commit refuses (the owner's ruling of 2026-12-01). That check is
# bridge_core's ONE function over handoff's ONE list, imported here rather
# than copied, so the two drains cannot drift. Needs-revision keeps
# _require_reviewer above.
from bridge_core.pending_writes import _require_named_reviewer  # noqa: E402


def approve_pending_write(proposal_id: str, *, approved_by: str) -> Proposal:
    """
    Mark a pending proposal as approved.

    Approval is not commitment. The underlying Stack tool is not called here.
    """
    approved_by = _require_named_reviewer(approved_by, "approved_by")
    proposal, path = _load_proposal(proposal_id)

    if proposal.status != "pending":
        raise ValueError(
            f"Cannot approve proposal in status '{proposal.status}' — must be 'pending'"
        )

    proposal.status = "approved"
    proposal.reviewed_by = approved_by
    proposal.reviewed_at = record_stamp(datetime.now(timezone.utc))

    _save_proposal(proposal, path)
    append_audit_event(
        AuditEvent.APPROVED,
        proposal_id=proposal_id,
        actor=approved_by,
        details={"tool": proposal.tool, "risk_level": proposal.risk_level},
    )
    logger.info("Proposal approved: %s by %s", proposal_id, approved_by)
    return proposal


_BRIDGE_URL = "http://127.0.0.1:8100/api/call"

# Bridge → Stack layer translation. The bridge schema uses "reflection" as a
# semantic concept; the Stack's record_insight accepts only
# ground_truth | hypothesis | open_thread.
_LAYER_MAP = {"reflection": "hypothesis"}

# Commit targets whose Stack inputSchema declares source_instance, so the
# PROPOSAL's substrate identity can ride the commit instead of the drain
# operator's. Mirrors bridge_core.pending_writes.PROVENANCE_PASSTHROUGH_TARGETS.
#
# CORRECTED: this comment used to say the literal was kept separate "because
# this legacy module imports nothing from bridge_core". That is false and has
# been for a while — this module imports `bridge_core.target_risk` in six
# places and, at the bottom of the file, imports the whole reject-edge state
# machine from `bridge_core.pending_writes` precisely so the two substrates
# cannot drift. A duplicated literal justified by a reason that is not true is
# how a stale copy survives review.
#
# THE REAL PATTERN, which is mixed on purpose: BEHAVIOUR is imported (one
# implementation, no drift possible); DECLARATIONS OF WHAT THE REMOTE SCHEMA
# ACCEPTS are duplicated per substrate, because each bridge may legitimately
# face a Stack of a different version, and are held together by an equality
# test rather than by an import. Kept separate on that basis, and asserted
# equal by test_bridge_drain_provenance / test_ring2_post_v121_regressions.
PROVENANCE_PASSTHROUGH_TARGETS: frozenset[str] = frozenset(
    # record_open_thread JOINED 2026-12-02 (version 2, Task 11): it has
    # declared and stored source_instance since 2026-08-28, and a drained
    # thread landed with no author because this set did not name it.
    {"handoff", "close_session", "record_insight", "record_open_thread"}
)


# Commit targets whose LIVE Stack inputSchema declares `original_timestamp`.
# Mirrors bridge_core's set for the same reason VERIFIED_BY_TARGETS is scoped:
# since `_reject_unknown_params`, forwarding an undeclared parameter turns
# every commit carrying it into a hard Stack-side error.
ORIGINAL_TIMESTAMP_TARGETS: frozenset[str] = frozenset(
    {"record_insight", "record_learning", "record_open_thread"}
)

# Commit targets on which the Stack only WARNS about an argument it does not
# declare, each with its LIVE inputSchema property names in declaration order:
# this drain refuses such a commit itself, before the POST (design D7, Review
# Focus 5). Mirrors bridge_core.pending_writes.ARGUMENT_SCREEN_TARGETS, whose
# comment gives the reason and why it is empty today (the Stack refuses on every
# commit target since plan 1's final fix wave); the screen itself is imported
# from there, and the two literals are held equal, and to the Stack's
# list_tools(), by test.
ARGUMENT_SCREEN_TARGETS: dict[str, tuple[str, ...]] = {}


def build_commit_arguments(proposal: Proposal) -> dict[str, Any]:
    """
    Build the exact ``arguments`` dict forwarded to the Stack REST call.

    THE PORT, 2026-08-30. bridge_core has carried provenance passthrough since
    2026-08-03; this module — the one every ChatGPT drain runs through — had
    neither the target set nor the injection. So v1.21.0's "every Ring-2 commit
    carries its proposer" was true for grok and FALSE for openai, and a drained
    ChatGPT proposal landed under whatever identity its args happened to hold,
    defaulting to "unknown" under the drain operator's session. A guarantee that
    holds on one substrate and not the other is not a guarantee; it is a
    guarantee-shaped belief, which is worse, because nobody re-checks it.

    ASSEMBLY LIVES HERE, ABOVE THE DRY RUN, ON PURPOSE. This module used to
    translate the layer inside the ``live`` block, AFTER the dry-run early
    return — so ``bridge commit <id>`` previewed ``proposal.arguments`` raw and
    the wire sent something else. A review surface that differs from the wire is
    how 'unknown' authorship shipped in the first place: Anthony approved bodies
    that looked complete. One assembly point, two surfaces, no drift.

    The envelope's source_instance WINS over anything already in the args dict.
    A proposal file is reviewable state; the envelope's value is what the
    identity gate established at proposal time.

    session_id deliberately does NOT travel: handoff and close_session expose no
    session parameter (server.py stamps its own spiral session), so there is
    nothing to inject it into. It stays in the proposal envelope and the audit
    trail, which remain the record of the proposer's session identity.
    """
    commit_args = dict(proposal.arguments)

    if "layer" in commit_args:
        commit_args["layer"] = _LAYER_MAP.get(commit_args["layer"], commit_args["layer"])

    if proposal.commit_target in PROVENANCE_PASSTHROUGH_TARGETS:
        commit_args["source_instance"] = proposal.source_instance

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


_ALLOWED_COMMIT_TARGETS = frozenset(COMMIT_TARGETS.values())


def _precondition_check(proposal: Proposal) -> list[str]:
    """
    Run all pre-commit guards. Returns a list of blocking reasons.
    Empty list = safe to commit.
    """
    errors: list[str] = []

    if proposal.status != "approved":
        errors.append(f"status is '{proposal.status}', not 'approved'")

    if proposal.status == "committed":
        errors.append("proposal has already been committed")

    if proposal.commit_target not in _ALLOWED_COMMIT_TARGETS:
        errors.append(f"commit_target '{proposal.commit_target}' is not a Ring 2 allowed target")

    if proposal.risk_level == RiskLevel.CRITICAL and proposal.compass_check_result != "PROCEED":
        errors.append(
            "CRITICAL risk proposals require compass_check_result='PROCEED' before commit — "
            "call compass_check, include the result in the proposal, then re-approve"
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

    # Verify the immutable creation-time fields have not been tampered with.
    # Lifecycle fields (status, reviewed_by, reviewed_at, revision_notes, commit_result)
    # are intentionally mutable — exclude them from hash verification.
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
    # Restore the creation-time values for fields that change during approval
    creation_snapshot["status"] = "pending"
    creation_snapshot["reviewed_by"] = None
    creation_snapshot["reviewed_at"] = None
    creation_snapshot["revision_notes"] = None
    creation_snapshot["commit_result"] = None
    recomputed = hash_pending_write(creation_snapshot, proposal.prev_hash)
    if recomputed != proposal.audit_hash:
        errors.append("proposal audit_hash mismatch — core fields may have been tampered with")

    return errors


def _record_commit_failure(
    proposal_id: str,
    proposal: Proposal,
    path: Path,
    error: str,
    stack_response: dict | None,
    committed_by: str,
) -> Proposal:
    """Record a live commit that did not land, and return the proposal.

    Twin of bridge_core.pending_writes._record_commit_failure. ``stack_response``
    is the Stack's answer when it refused the POST, or None when this drain
    refused before posting (ARGUMENT_SCREEN_TARGETS); the record then says
    ``posted: False`` rather than carry a response nobody sent. The audit events
    carry ``proposal_id`` as the caller passed it, as this module always has.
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
        AuditEvent.COMMIT_FAILED,
        proposal_id=proposal_id,
        actor=committed_by,
        details={
            "tool": proposal.tool,
            "commit_target": proposal.commit_target,
            "live": True,
            "error": error,
            **({} if posted else {"posted": False}),
        },
    )
    # Verify the chain on THIS branch too — see the bridge_core twin.
    ok, msg = verify_chain()
    if not ok:
        logger.error("CHAIN BROKEN after failed commit: %s", msg)
        append_audit_event(
            AuditEvent.CHAIN_BROKEN,
            proposal_id=proposal_id,
            actor=committed_by,
            details={"message": msg, "after": "commit_failed"},
        )

    logger.error(
        "Proposal %s: %s → %s — NOT committed",
        "REJECTED by Stack" if posted else "REFUSED by the drain before the POST",
        proposal_id,
        error,
    )
    return proposal


def commit_pending_write(proposal_id: str, live: bool = False, *, committed_by: str) -> Proposal:
    """
    Execute an approved proposal against the Stack.

    live=False (default): dry-run — returns proposal with would_call info, no Stack write.
    live=True: runs precondition checks, calls the bridge REST API, writes result back.

    ChatGPT cannot trigger live=True — only Anthony's terminal has that authority.
    """
    # The orderer's name (_require_orderer: approve's rule plus the commit-only
    # refusals), checked BEFORE anything is read or written. Nothing else about who may commit
    # changes here: no tier, scope, approval path or status besides "a name
    # is given".
    # The commit-only refusals (placeholder words, "bridge") are bridge_core's
    # one definition, imported, so the two drains cannot drift.
    from bridge_core.pending_writes import _require_orderer

    committed_by = _require_orderer(committed_by)
    proposal, path = _load_proposal(proposal_id)

    # Pre-commit validation (always runs)
    errors = _precondition_check(proposal)
    if errors:
        raise ValueError("Pre-commit checks failed:\n" + "\n".join(f"  • {e}" for e in errors))

    # Assembled BEFORE the dry-run branch so the review surface and the wire
    # cannot diverge — see build_commit_arguments.
    commit_args = build_commit_arguments(proposal)

    # Assembled BEFORE the dry-run branch so the review surface and the wire
    # cannot diverge — see build_commit_arguments.
    commit_args = build_commit_arguments(proposal)

    # THIS DRAIN'S OWN SCREEN (ARGUMENT_SCREEN_TARGETS), the behaviour imported
    # from bridge_core so the two substrates cannot drift. Decided from the
    # stored proposal alone: before the dry run returns, so the review surface
    # says what the live call will do, and before the token, which a refusal
    # never needs.
    from bridge_core.pending_writes import undeclared_argument_refusal

    refusal = undeclared_argument_refusal(
        proposal.commit_target, commit_args, ARGUMENT_SCREEN_TARGETS
    )

    if not live:
        # Returned on the in-memory proposal only: a dry run saves nothing, and
        # a committed_by on a proposal that was never committed would be false.
        proposal.committed_by = committed_by
        # Dry-run: show the body a live commit would actually send
        # (layer translated, provenance injected).
        proposal.commit_result = {
            "mocked": False,
            "live": False,
            "would_call": proposal.commit_target,
            "with_arguments": commit_args,
        }
        if refusal:
            proposal.commit_result["would_refuse"] = refusal
        return proposal

    if refusal:
        return _record_commit_failure(proposal_id, proposal, path, refusal, None, committed_by)

    # ── Live commit ───────────────────────────────────────────────────────────
    token = os.environ.get("BRIDGE_TOKEN", "")
    if not token:
        raise RuntimeError("BRIDGE_TOKEN not set — cannot commit without auth")

    try:
        response = httpx.post(
            _BRIDGE_URL,
            json={"tool": proposal.commit_target, "arguments": commit_args},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=30.0,
        )
        response.raise_for_status()
        stack_result = response.json()
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"Stack returned {e.response.status_code}: {e.response.text}") from e
    except httpx.RequestError as e:
        raise RuntimeError(f"Could not reach bridge at {_BRIDGE_URL}: {e}") from e

    # FAIL CLOSED ON A WRITE THE STACK REJECTED. The bridge answers HTTP 200 with
    # {"ok": false, "error": ...} when the Stack handler raises, so
    # raise_for_status() sees success and the old code stamped "committed" on a
    # write that never landed. `ok` must be EXPLICITLY present and falsy —
    # absence is not failure. Twin of the guard in bridge_core.pending_writes.
    if isinstance(stack_result, dict) and "ok" in stack_result and not stack_result["ok"]:
        stack_error = stack_result.get("error") or "Stack rejected the write (ok=false)"
        return _record_commit_failure(
            proposal_id, proposal, path, stack_error, stack_result, committed_by
        )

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
        AuditEvent.COMMITTED,
        proposal_id=proposal_id,
        actor=committed_by,
        details={
            "tool": proposal.tool,
            "commit_target": proposal.commit_target,
            "live": True,
            "mocked": False,
        },
    )

    # Verify chain is still intact after the commit event
    ok, msg = verify_chain()
    if not ok:
        logger.error("CHAIN BROKEN after commit: %s", msg)
        append_audit_event(
            AuditEvent.CHAIN_BROKEN,
            proposal_id=proposal_id,
            actor=committed_by,
            details={"message": msg},
        )
    else:
        logger.info("Chain verified after commit: %s", msg)

    logger.info("Proposal committed (LIVE): %s → %s", proposal_id, proposal.commit_target)
    return proposal


def retry_pending_write(proposal_id: str, *, actor: str) -> Proposal:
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
    actor = _require_named_reviewer(actor, "actor")
    proposal, path = _load_proposal(proposal_id)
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
        AuditEvent.RETRY_ARMED,
        proposal_id=proposal_id,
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
        "Proposal re-armed after failed commit: %s by %s (prior error: %s)",
        proposal_id,
        actor,
        prior_error,
    )
    return proposal


# THE REJECT-EDGE STATE MACHINE. Imported from bridge_core so the two
# substrates cannot drift: this module and bridge_core/pending_writes.py are
# separate implementations of the same governance, and the last time a
# guarantee held on one and not the other (provenance passthrough, 2026-08-03
# -> 2026-08-30) it was "true for grok and FALSE for openai" for 27 days
# without anybody noticing. A guarantee that holds on one substrate is not a
# guarantee; it is a guarantee-shaped belief.
from bridge_core.pending_writes import (  # noqa: E402
    _REJECTABLE_STATUSES,
    _REVOCABLE_STATUSES,
    _reject_refusal_message,
)


def reject_pending_write(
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
    2026-05-25/27) have therefore sat in the queue with no exit, and ``reject``
    answered "Cannot reject proposal in status 'approved'".

    THE FLAG IS THE GATE, and it is deliberately not a default. Un-approving is
    a governance act on a human's decision, not a queue-tidying convenience —
    it must be typed on purpose. Default ``reject`` keeps refusing an approved
    proposal with the same error it always gave, now with a pointer to the flag.

    ``committed`` IS NEVER REVOCABLE, flag or not: that write is already in the
    chronicle, and a queue that says "rejected" over a chronicle that says
    "written" is a worse record than no edge at all.

    ``commit_result`` IS LEFT UNTOUCHED — it is the evidence of what actually
    happened at the Stack, and a revocation must not edit that history.
    """
    rejected_by = _require_named_reviewer(rejected_by, "rejected_by")
    proposal, path = _load_proposal(proposal_id)

    allowed = _REVOCABLE_STATUSES if revoke_approval else _REJECTABLE_STATUSES
    if proposal.status not in allowed:
        raise ValueError(_reject_refusal_message(proposal.status, revoke_approval))

    # Captured BEFORE the assignments below overwrite them. These three fields
    # ARE the approval being revoked; losing them to the reject stamp would
    # leave a chain that cannot say who had approved this, or when.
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
            AuditEvent.APPROVAL_REVOKED,
            proposal_id=proposal_id,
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
            "Proposal APPROVAL REVOKED: %s by %s (was approved by %s at %s) reason=%s",
            proposal_id,
            rejected_by,
            prior_reviewed_by,
            prior_reviewed_at,
            reason,
        )
        return proposal

    append_audit_event(
        AuditEvent.REJECTED,
        proposal_id=proposal_id,
        actor=rejected_by,
        details={"reason": reason, "tool": proposal.tool},
    )
    logger.info("Proposal rejected: %s reason=%s", proposal_id, reason)
    return proposal


def needs_revision_pending_write(proposal_id: str, notes: str, *, actor: str) -> Proposal:
    """Send a proposal back for revision with notes."""
    actor = _require_reviewer(actor, "actor")
    proposal, path = _load_proposal(proposal_id)

    if proposal.status != "pending":
        raise ValueError(f"Cannot mark needs_revision for proposal in status '{proposal.status}'")

    proposal.status = "needs_revision"
    proposal.revision_notes = notes

    _save_proposal(proposal, path)
    append_audit_event(
        AuditEvent.NEEDS_REVISION,
        proposal_id=proposal_id,
        actor=actor,
        details={"notes": notes, "tool": proposal.tool},
    )
    logger.info("Proposal needs revision: %s", proposal_id)
    return proposal


def list_pending_writes(status: str | None = None) -> list[dict]:
    """
    List proposals, optionally filtered by status.
    Returns a summary list (not full proposal objects).
    """
    _pending_dir().mkdir(parents=True, exist_ok=True)
    results = []
    for path in sorted(_pending_dir().glob("*.json")):
        try:
            d = json.loads(path.read_text())
            if status is None or d.get("status") == status:
                results.append(
                    {
                        "proposal_id": d.get("proposal_id"),
                        "timestamp": d.get("timestamp"),
                        "tool": d.get("tool"),
                        "source_instance": d.get("source_instance"),
                        "status": d.get("status"),
                        "risk_level": d.get("risk_level"),
                        "proposed_layer": d.get("proposed_layer"),
                        "file": path.name,
                    }
                )
        except (json.JSONDecodeError, OSError):
            logger.warning("Skipping unreadable proposal file: %s", path.name)
    return results
