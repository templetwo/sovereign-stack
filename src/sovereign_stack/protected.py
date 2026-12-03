"""
Protected-Source Layer — coupled-retrieval invariant (protected-source build).

A protected record is **accessible whenever**, on one binding condition:
any read that returns its content MUST carry its **stakes** (the prose
description of the human's lived experience) coupled in the same payload,
inseparably. The words cannot be retrieved without the weight.
**Decoupling is the violation.** (spec §1, §5.3)

This module is the data layer for that invariant, mirroring provenance.py:
pure logic, all paths parameterized, NO directory creation at import.

Three pieces:

1. **Designation ledger** — an out-of-band, append-only
   ``protected.jsonl``, keyed by **derived claim id** (the same
   sha256(timestamp+domain+content) identity provenance/supersessions use,
   computed on read, never stored). A record is marked protected by
   appending a ledger entry; no migration, no rewrite of the source JSONL.
   Mirrors the supersession ledger pattern (load -> fold -> latest action
   per claim wins; ``unprotect`` nullifies, restoring the bare record).

2. **Archive-coupled stakes** — the stakes prose lives in the
   hash-verified verbatim archive layer (``archives/index.jsonl`` +
   content-addressed blob), so it inherits tamper-evidence. The ledger
   entry holds only the pointer (``stakes_archive_id``) + designation
   metadata. ``load_stakes`` re-reads and re-hashes the blob, returning
   ``(content, verdict)`` where verdict is the recall_exchange vocabulary.

3. **Human gate** — ``designate_protected`` requires a non-empty
   ``designated_by`` naming the approving human (same posture as
   policies.set_policy: there is NO automated path into the ledger).

The coupled-retrieval ENFORCEMENT (attach stakes / fail-closed to the
typed sentinel) lives at the read chokepoint in memory.finalize_read; the
typed sentinel itself is ProtectedStakesUnavailable here so both the
chokepoint and the decoupling audit can recognize it.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from sovereign_stack import provenance
from sovereign_stack.instants import stamp_key

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

PROTECTED_ACTIONS = ("protect", "unprotect")

# What collect_protected_drawer returns when the protected list could not be
# read whole. A word, never a number, so no surface can print it as a count;
# render_protected_boot_line gives it its own text.
PROTECTED_LIST_UNREADABLE = "unreadable"

# THE ONE READ BOUND for the readers that bound the list (the signal ledger and
# the bridge's seat guard; load_protected(..., max_bytes=...)).
#   WHO: set at 4 MiB by the signal ledger (2026-09-06) and the bridge's seat
#     guard, each its own copy; made one value here by HQ's review on
#     2026-12-02 (version 2, "one reader"), the number unchanged.
#   WHY: both readers consult the list on every read or every seat request, so
#     an unbounded read is read amplification; a list grown past this is a fact
#     to refuse on, never to truncate through.
#   MEASURED FROM: the signal ledger's note of 2026-09-06, a live list of
#     2,275 bytes / 4 records, so about three orders of magnitude of headroom.
#   WHEN REACHED: the read stops at the bound plus one byte and refuses with
#     the shared refusal, which says the list holds more than this many bytes.
#     The signal ledger then withholds every concern; the seat guard refuses
#     every seat call. Other callers of load_protected pass no bound (as before).
PROTECTED_LIST_MAX_BYTES = 4 * 1024 * 1024

# Verdict vocabulary for a stakes load, identical to the archive layer's
# recall_exchange / verify_archive_ref vocabulary.
STAKES_VERDICTS = ("verified", "mismatch", "missing", "unreadable", "ambiguous", "unknown")

# The two-word index (Policy 2a): each protected record carries a one-word
# SUBJECT and a one-word EMOTION (e.g. father / loss). A "word" is a single
# run of letters/digits/hyphen/underscore — no internal whitespace, lowercased
# on normalize. The pair + datetime is the record's surfaced IDENTITY (the
# threshold), not its content.
_INDEX_WORD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def normalize_index_word(value: str, field: str) -> str:
    """
    Validate + lowercase-normalize a one-word index tag (subject | emotion).

    A single non-empty word: lowercased, stripped; rejects empty,
    whitespace-containing (multi-word), and otherwise-malformed values.

    Raises:
        ProtectedError: empty / multi-word / malformed.
    """
    if not isinstance(value, str):
        raise ProtectedError(f"{field} must be a single non-empty word, got {value!r}")
    word = value.strip().lower()
    if not word:
        raise ProtectedError(f"{field} must be a single non-empty word (got empty)")
    if not _INDEX_WORD_RE.match(word):
        raise ProtectedError(
            f"{field} must be a single word (letters/digits/-/_; no spaces), got {value!r}"
        )
    return word


def default_protected_path() -> Path:
    """The live protected-designation ledger path. Computed on call, never at import."""
    return provenance.default_chronicle_root() / "protected.jsonl"


# ── Exceptions ───────────────────────────────────────────────────────────────


class ProtectedError(ValueError):
    """Base for protected-layer failures (bad gate, malformed record)."""


class ProtectedGateError(ProtectedError):
    """The human gate fired — designation attempted without an approving human."""


class ProtectedLedgerUnreadable(Exception):
    """The protected list exists and could not be read whole, so no reader can
    tell which records are designated, and every reader that consults it
    refuses instead of returning entries.

    Derived from Exception directly, not from ProtectedError, ValueError or
    OSError, so that no narrower handler (``except OSError`` in the_ground,
    ``except ProtectedError`` at the opener) catches it by accident and turns
    the refusal into "nothing here". The message names the file only as
    protected.jsonl under the chronicle folder: no absolute path and nothing
    from the file's content. The full path is logged once where it is raised.
    """


# ── The typed fail-closed sentinel ───────────────────────────────────────────


class ProtectedStakesUnavailable(dict):
    """
    The fail-closed result: a protected record whose stakes could NOT be
    loaded/verified. Content is WITHHELD, never returned bare (spec §5.3).

    A ``dict`` subclass (codebase idiom — cf. memory.DedupedInsightPath(str))
    so it survives the recall tail untouched: ``insights[:limit]``, the
    ``.pop("_match_count")`` strip, and ``with_ids`` annotation all operate
    on dicts. It carries:
      - ``_protected``: True (the marker the decoupling audit keys on)
      - ``_stakes_withheld``: True
      - ``_stakes_verdict``: why the stakes failed (missing|mismatch|...)
      - ``claim_id``: the TRUE derived id of the withheld record (stashed at
        construction so with_ids never re-derives it from absent content)
      - ``timestamp`` / ``domain``: locator hints only — enough to know
        WHICH record is withheld without leaking its content
      - a human-legible ``content`` REPLACEMENT explaining the withholding

    Identity (``__class__``) is the load-bearing signal: callers test
    ``isinstance(x, ProtectedStakesUnavailable)``.
    """

    WITHHELD_NOTICE = (
        "[protected record; stakes unavailable; content withheld] "
        "This record is designated protected: its content may only be "
        "returned coupled with its stakes (the human's lived experience). "
        "The stakes could not be loaded/verified, so the content is "
        "withheld rather than returned decoupled."
    )

    @classmethod
    def from_entry(cls, entry: dict, claim_id: str, verdict: str) -> ProtectedStakesUnavailable:
        sentinel = cls()
        sentinel["_protected"] = True
        sentinel["_stakes_withheld"] = True
        sentinel["_stakes_verdict"] = verdict
        sentinel["claim_id"] = claim_id
        # Locator hints only — NOT the protected content.
        sentinel["timestamp"] = entry.get("timestamp", "")
        sentinel["domain"] = entry.get("domain", "")
        sentinel["content"] = cls.WITHHELD_NOTICE
        return sentinel


# ── Designation ledger (read / fold) ─────────────────────────────────────────


def _unreadable(path: Path, fault: str) -> ProtectedLedgerUnreadable:
    """Log the full path once, at error level, and build the plain refusal."""
    logger.error("protected list %s could not be read whole: %s", path, fault)
    return ProtectedLedgerUnreadable(
        f"The protected list (protected.jsonl under the chronicle folder) could not be read whole: {fault}. "
        "No entry is returned while the list cannot be read."
    )


def unreadable_list_refusal(ledger_path: Path, fault: str) -> ProtectedLedgerUnreadable:
    """The shared refusal, for a reader that adds a check of its own on top of
    read_protected_ledger (a read bound, say): same words, same exception, the
    file named only as protected.jsonl under the chronicle folder. The full
    path is logged once at error level, never put in the text."""
    return _unreadable(Path(ledger_path), fault)


def read_protected_ledger(ledger_path: Path, max_bytes: int | None = None) -> list[dict]:
    """
    THE STRICT READER: every protected-ledger record in file order, or a raise.

    The rule is the Descent's (descent._ledger_bytes + descent._require_ledgers),
    lifted here so the shared path refuses exactly what that check refuses:

      - ABSENT means os.lstat finds no entry: return []. A dangling or looping
        symlink EXISTS and is unreadable, never absent. Any other lstat
        failure refuses too.
      - Opened O_NONBLOCK (a named pipe answers at once instead of blocking),
        and it must be a regular file; it is read whole and decoded as UTF-8.
      - Lines are split as the text reader splits them (universal newlines);
        every non-blank line must be a JSON object with an ``action`` in
        PROTECTED_ACTIONS and a text ``claim_id``.

    Anything else raises ProtectedLedgerUnreadable. A list that is absent,
    empty, or well formed returns exactly the records the old skip-corrupt
    reader returned.

    ``max_bytes`` (None = no bound, the default): when given, at most
    max_bytes + 1 bytes are read, and a list holding more than max_bytes
    refuses. The bound holds on what is actually read, not on a size taken
    before the read.
    """
    path = Path(ledger_path)
    try:
        os.lstat(path)
    except FileNotFoundError:
        return []  # no list at this root (created lazily on first append)
    except OSError as exc:
        raise _unreadable(path, "it could not be opened") from exc
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise _unreadable(path, "it could not be opened") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _unreadable(path, "it is not a regular file")
        chunks: list[bytes] = []
        total = 0
        while True:
            want = 1 << 20 if max_bytes is None else min(1 << 20, max_bytes + 1 - total)
            if want <= 0:
                break
            chunk = os.read(fd, want)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if max_bytes is not None and total > max_bytes:
            raise _unreadable(path, f"it holds more than the read bound of {max_bytes} bytes")
    except ProtectedLedgerUnreadable:
        raise
    except OSError as exc:
        raise _unreadable(path, "it could not be read") from exc
    finally:
        os.close(fd)
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _unreadable(path, "it is not UTF-8") from exc
    records: list[dict] = []
    for lineno, raw in enumerate(io.StringIO(text, newline=None), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError) as exc:
            raise _unreadable(path, f"line {lineno} does not parse") from exc
        if not (
            isinstance(record, dict)
            and record.get("action") in PROTECTED_ACTIONS
            and isinstance(record.get("claim_id"), str)
        ):
            raise _unreadable(path, f"line {lineno} is not a designation the fold can use")
        records.append(record)
    return records


def load_protected(ledger_path: Path, max_bytes: int | None = None) -> list[dict]:
    """
    Read all protected-ledger records in file order. Missing ledger -> []
    (created lazily on first append; reading never creates it).

    RAISES ProtectedLedgerUnreadable when the list exists and cannot be read
    whole, including a line that does not parse or is not a designation the
    fold can use (read_protected_ledger). Raising is the default so that a
    caller written later cannot forget: a skipped designation is a protected
    record returned without its stakes.
    """
    return read_protected_ledger(Path(ledger_path), max_bytes=max_bytes)


def fold_protected(records: list[dict]) -> dict[str, dict]:
    """
    Fold the append-only ledger into effective state: a map of
    claim_id -> its latest effective ``protect`` record. Latest action per
    claim wins; ``unprotect`` nullifies (restores the bare record). The
    full record is kept so the chokepoint gets the stakes pointer +
    metadata for free.
    """
    fold: dict[str, dict] = {}
    for record in records:
        action = record.get("action")
        cid = record.get("claim_id")
        if action not in PROTECTED_ACTIONS or not isinstance(cid, str):
            continue
        if action == "unprotect":
            fold.pop(cid, None)
        else:
            fold[cid] = record
    return fold


def load_protected_fold(chronicle_root: str | Path) -> dict[str, dict]:
    """Convenience: load + fold the protected ledger under a chronicle root.

    RAISES ProtectedLedgerUnreadable when the list exists and cannot be read
    whole (see read_protected_ledger); absent -> {}.
    """
    ledger_path = Path(chronicle_root) / "protected.jsonl"
    return fold_protected(load_protected(ledger_path))


# ── Archive-coupled stakes ───────────────────────────────────────────────────


def load_stakes(stakes_archive_id: str, chronicle_root: str | Path) -> tuple[str | None, str]:
    """
    Load the stakes prose from the hash-verified archive layer and verify
    its integrity (the coupling vehicle, spec §5.2 / open-question #1
    answer: archive-coupled).

    Re-resolves ``stakes_archive_id`` (full sha256 or unique prefix) in
    ``chronicle_root/archives/index.jsonl``, reads the blob bytes off disk,
    recomputes sha256, compares to the indexed hash — the same Fetch
    Determinism guarantee recall_exchange gives.

    Returns ``(content, verdict)``:
      - ("...the stakes prose...", "verified")  when bytes present + intact
      - (None, "mismatch")  bytes present but hash changed (tamper)
      - (None, "missing")   index record exists, bytes gone from disk
      - (None, "unreadable") bytes could not be read inside the wall clock
      - (None, "ambiguous") prefix matches multiple distinct archives
      - (None, "unknown")   no archive record / empty pointer

    Only "verified" is safe to couple; every other verdict is a
    fail-closed condition at the chokepoint. The read is bounded
    (provenance.read_blob_bounded): a wedged or dataless blob must not be
    able to hang the event loop, and "unreadable" is fail-closed like every
    other non-verified verdict — the gate is unchanged in strength.
    """
    ref = (stakes_archive_id or "").strip()
    if not ref:
        return None, "unknown"
    records = provenance._read_archive_index(Path(chronicle_root))
    matches = [r for r in records if str(r.get("archive_id", "")).startswith(ref)]
    if not matches:
        return None, "unknown"
    exact = [r for r in matches if r.get("archive_id") == ref]
    if exact:
        record = exact[-1]
    elif len({r.get("archive_id") for r in matches}) > 1:
        return None, "ambiguous"
    else:
        record = matches[-1]

    content, verdict = provenance.read_blob_bounded(Path(record.get("path", "")))
    if content is None:
        return None, verdict
    recomputed = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if recomputed != record.get("sha256"):
        return None, "mismatch"
    return content, "verified"


# ── Designation (the human-gated writer) ─────────────────────────────────────


def build_protected_record(
    *,
    claim_id: str,
    stakes_archive_id: str,
    designated_by: str,
    subject: str | None = None,
    emotion: str | None = None,
    entry_timestamp: str = "",
    action: str = "protect",
    reason: str = "",
    by: str = "",
    timestamp: str | None = None,
) -> dict:
    """
    Build one protected-ledger record in the canonical schema. Validates
    the gate + id core so a hand-built record can't poison the fold.

    The two-word index (Policy 2a): a ``protect`` record carries a one-word
    ``subject`` + one-word ``emotion`` (validated/normalized) and the
    underlying entry's timestamp as ``entry_timestamp`` — the INDEX datetime
    (distinct from the record's own ``timestamp``, which is the designation
    time). Using the entry timestamp keeps the index datetime consistent with
    the claim id (timestamp+domain+content), so "the same two words recorded
    on different datetimes are distinct records" is coherent.

    Raises:
        ProtectedGateError: designated_by missing/empty (the human gate).
        ProtectedError: invalid action, non-64-hex claim_id, a ``protect``
            record without a stakes_archive_id pointer, or a ``protect``
            record whose subject/emotion is missing/multi-word/malformed.
    """
    if not isinstance(designated_by, str) or not designated_by.strip():
        raise ProtectedGateError(
            "designated_by is required — protected designation is human-gated;"
            " name the human who approved this (there is no automated path)"
        )
    if action not in PROTECTED_ACTIONS:
        raise ProtectedError(f"invalid protected action {action!r} (valid: {PROTECTED_ACTIONS})")
    if not isinstance(claim_id, str) or not provenance._FULL_ID_RE.match(claim_id):
        raise ProtectedError(f"claim_id must be a full 64-hex claim id, got {claim_id!r}")

    norm_subject: str | None = None
    norm_emotion: str | None = None
    if action == "protect":
        if not isinstance(stakes_archive_id, str) or not stakes_archive_id.strip():
            raise ProtectedError(
                "protect requires stakes_archive_id — the pointer to the"
                " archive-coupled stakes prose (the coupling vehicle)"
            )
        # The two-word index is required on protect — it IS the surfaced
        # identity (the threshold) and the retrieval key.
        norm_subject = normalize_index_word(subject, "subject")
        norm_emotion = normalize_index_word(emotion, "emotion")

    return {
        "action": action,
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        "claim_id": claim_id,
        "stakes_archive_id": stakes_archive_id.strip() if stakes_archive_id else None,
        "subject": norm_subject,
        "emotion": norm_emotion,
        "entry_timestamp": entry_timestamp or "",
        "designated_by": designated_by.strip(),
        "reason": reason,
        "by": by,
    }


def append_protected(ledger_path: Path, record: dict) -> dict:
    """
    Append one record to the protected ledger (parent dir created lazily —
    first write, never import). Validates the action/id core so a
    hand-built record can't poison the fold. Returns the record.
    """
    if record.get("action") not in PROTECTED_ACTIONS:
        raise ProtectedError(f"invalid protected action {record.get('action')!r}")
    cid = record.get("claim_id")
    if not isinstance(cid, str) or not provenance._FULL_ID_RE.match(cid):
        raise ProtectedError(f"claim_id must be a full 64-hex claim id, got {cid!r}")
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    return record


def designate_protected(
    *,
    claim_ref: str,
    stakes_archive_id: str,
    designated_by: str,
    chronicle_root: str | Path,
    subject: str | None = None,
    emotion: str | None = None,
    reason: str = "",
    by: str = "",
    action: str = "protect",
) -> dict:
    """
    The human-gated designation entry point — only a human invokes this; it
    NEVER auto-designates anything (spec §5.1, §6).

    Resolves ``claim_ref`` (full id or unique prefix) to its full 64-hex
    claim id against insights/ + quarantine, verifies the stakes pointer
    resolves AND the stakes bytes are intact in the archive (a protect
    record must point at loadable stakes, else the invariant could never be
    honored), then appends one ledger record.

    Args:
        claim_ref: The record to protect — full claim id or unique prefix.
        stakes_archive_id: Archive id of the already-archived stakes prose
            (use ExperientialMemory.archive_exchange to store it first).
        designated_by: REQUIRED, non-empty — the human who approved this.
            The procedural gate; no automated path.
        chronicle_root: The chronicle root (insights/, archives/, the
            ledger all resolve from here).
        subject / emotion: REQUIRED on protect — the two-word index (each a
            single word, e.g. "father" / "loss"). Lowercase-normalized;
            multi-word/empty values are rejected. This pair + the entry's
            datetime is the record's surfaced identity (the threshold).
        reason / by: Optional locator/attribution (``by`` = recording
            instance, NOT a session_id).
        action: "protect" (default) or "unprotect".

    Returns:
        The appended ledger record.

    Raises:
        ProtectedGateError: designated_by missing/empty.
        ProtectedError: unresolvable claim_ref, or (on protect) a stakes
            pointer that does not resolve to verified archive bytes.
        provenance.ProvenanceError / ClaimNotFoundError / AmbiguousClaimError:
            propagated from claim resolution.
    """
    if not isinstance(designated_by, str) or not designated_by.strip():
        raise ProtectedGateError(
            "designated_by is required — protected designation is human-gated;"
            " name the human who approved this (there is no automated path)"
        )
    root = Path(chronicle_root)
    entry, _file, _location = provenance.resolve_claim(claim_ref, root)
    claim_id = provenance.derive_claim_id(entry)

    if action == "protect":
        # The stakes MUST be loadable + intact at designation time — a
        # protect record that points at missing/tampered stakes would make
        # every future read fail-closed, defeating "accessible whenever".
        _content, verdict = load_stakes(stakes_archive_id, root)
        if verdict != "verified":
            raise ProtectedError(
                f"stakes_archive_id {stakes_archive_id!r} did not resolve to verified"
                f" archive bytes (verdict: {verdict}); archive the stakes prose first"
            )

    record = build_protected_record(
        claim_id=claim_id,
        stakes_archive_id=stakes_archive_id,
        designated_by=designated_by,
        subject=subject,
        emotion=emotion,
        entry_timestamp=provenance._preimage_field(entry, "timestamp"),
        action=action,
        reason=reason,
        by=by,
    )
    return append_protected(root / "protected.jsonl", record)


# ── Coupled-retrieval enforcement (used by the read chokepoint) ──────────────


def couple_or_withhold(entry: dict, record: dict, chronicle_root: str | Path) -> dict:
    """
    Apply the coupled-retrieval invariant to ONE protected entry (spec §5.3).

    Loads the stakes from the archive-coupled pointer and:
      - verified -> returns a COPY of the entry with the stakes attached
        inseparably as ``_stakes`` (the prose) + ``_stakes_verdict``
        ("verified") + ``_protected`` True. The content and its weight
        now travel in the SAME payload.
      - anything else -> returns the typed ProtectedStakesUnavailable
        sentinel (content withheld, never bare). FAIL-CLOSED.

    The input entry is never mutated. ``claim_id`` is derived once here and
    carried onto both outcomes so the with_ids path never re-derives it
    from a withheld body.
    """
    claim_id = provenance.derive_claim_id(entry)
    stakes_content, verdict = load_stakes(record.get("stakes_archive_id", ""), chronicle_root)
    if verdict != "verified" or stakes_content is None:
        return ProtectedStakesUnavailable.from_entry(entry, claim_id, verdict)
    coupled = dict(entry)
    coupled["_protected"] = True
    coupled["_stakes"] = stakes_content
    coupled["_stakes_verdict"] = verdict
    if record.get("designated_by"):
        coupled["_stakes_designated_by"] = record["designated_by"]
    return coupled


def enforce_coupling(
    entries: list[dict], fold: dict[str, dict], chronicle_root: str | Path
) -> list[dict]:
    """
    Run couple_or_withhold over a list, replacing every protected entry
    (claim id in ``fold``) with its coupled-or-withheld form and passing
    non-protected entries through untouched. Order preserved.

    This is the single pass the read chokepoint runs UNCONDITIONALLY (not
    gated on the supersession ledger), so a protected record with zero
    supersessions can never slip through bare.
    """
    if not fold:
        return entries
    out: list[dict] = []
    for entry in entries:
        # A sentinel that already withheld upstream is left alone.
        if isinstance(entry, ProtectedStakesUnavailable):
            out.append(entry)
            continue
        record = fold.get(provenance.derive_claim_id(entry))
        if record is None:
            out.append(entry)
        else:
            out.append(couple_or_withhold(entry, record, chronicle_root))
    return out


# ── Preview-safe withholding (spec §5.4 — truncating/preview surfaces) ────────

# The placeholder a truncating/preview surface substitutes for a protected
# record's content. The invariant (§5.3) is satisfied only where the FULL
# content and FULL stakes both travel; a surface that previews/truncates can
# never carry the full stakes, so an N-char slice of coupled content would
# itself be a decoupled leak. Such surfaces WITHHOLD to this notice instead —
# the record is still discoverable (the two-word index + consent gate is the
# full-content path). The notice deliberately contains NO original content.
PROTECTED_PREVIEW_NOTICE = "[protected record — open via the consent gate]"


def is_protected(entry: dict, fold: dict[str, dict]) -> bool:
    """True when ``entry`` derives to a claim id the folded ledger protects."""
    if not fold:
        return False
    return provenance.derive_claim_id(entry) in fold


def withhold_preview(entry: dict) -> dict:
    """
    Return a COPY of ``entry`` with its content replaced by the
    PROTECTED_PREVIEW_NOTICE — the correct outcome for a truncating or
    preview surface (a raw tail reader, a lineage preview, a digest line)
    that cannot carry the full stakes (§5.4). Locator fields (timestamp,
    domain) survive so the surface can still SAY a protected record is there
    without leaking WHAT it is. The input entry is never mutated.
    """
    out = dict(entry)
    out["content"] = PROTECTED_PREVIEW_NOTICE
    out["_protected"] = True
    out["_stakes_withheld"] = True
    return out


def withhold_coupled(entries: list[dict] | None) -> list[dict] | None:
    """
    Render-side tail of the coupling invariant for boot/summary/preview readers.

    ``finalize_read`` already returns every protected entry coupled
    (``_protected`` + ``_stakes``) or as the ProtectedStakesUnavailable
    sentinel. A reader that then prints ``content`` through a truncating or
    one-line renderer DROPS ``_stakes`` — a decoupled projection (§5.3/§5.4).
    Such readers pass their entry lists through here: every coupled entry is
    replaced by its withheld-preview copy (content -> PROTECTED_PREVIEW_NOTICE,
    ``_stakes`` dropped, locators kept). Keyed on the marker the chokepoint
    already set, so this is not a second designation lookup. Sentinels and
    ordinary entries pass through untouched (same objects), so ordinary output
    is byte-identical. ``None`` passes through.
    """
    if not entries:
        return entries
    out: list[dict] = []
    for e in entries:
        if (
            isinstance(e, dict)
            and not isinstance(e, ProtectedStakesUnavailable)
            and e.get("_protected")
            and not e.get("_stakes_withheld")
        ):
            w = withhold_preview(e)
            for k in ("_stakes", "_stakes_verdict", "_stakes_designated_by"):
                w.pop(k, None)
            out.append(w)
        else:
            out.append(e)
    return out


def couple_or_withhold_protected(
    entry: dict, fold: dict[str, dict], chronicle_root: str | Path
) -> dict:
    """
    Full-content coupling for a SINGLE entry against a folded ledger.

    For a full-content surface (one that returns the entry's whole body —
    e.g. inspect_claim's ``entry`` field): if ``entry`` is protected, return
    its coupled-or-withheld form (full content + stakes attached, or the
    typed ProtectedStakesUnavailable sentinel, fail-closed); otherwise return
    ``entry`` unchanged. A thin per-entry wrapper around couple_or_withhold so
    a caller that resolved one bare entry can gate it without re-walking the
    ledger. Empty fold -> entry unchanged (the byte-identity fast path).
    """
    if not fold:
        return entry
    record = fold.get(provenance.derive_claim_id(entry))
    if record is None:
        return entry
    return couple_or_withhold(entry, record, chronicle_root)


# ── The two-word index (Policy 2a) + the address (the surfaced identity) ──────

_ADDRESS_SEP = "/"


def build_address(subject: str, emotion: str, datetime_str: str, seq: int | None = None) -> str:
    """
    The record's surfaced IDENTITY: ``subject/emotion/datetime`` (Policy 2a/2b).

    A SEQUENCE NUMBER (``/seqN``) is appended ONLY when supplied — the caller
    appends it solely on a TRUE collision (two+ records sharing identical
    subject+emotion+datetime); omitted otherwise. The address names the shape,
    never the content.
    """
    address = _ADDRESS_SEP.join((subject, emotion, datetime_str or ""))
    if seq is not None:
        address += f"{_ADDRESS_SEP}seq{seq}"
    return address


def index_protected(fold: dict[str, dict]) -> list[dict]:
    """
    The two-word index over the whole protected set (Policy 2a) — the single
    helper that assigns addresses + collision sequence numbers, so the
    threshold surface (Policy 2b) and any retrieval reuse one source of truth.

    For each effective ``protect`` record in ``fold`` it produces an index
    row::

        {claim_id, subject, emotion, datetime, seq, address, record}

    DATETIME is the underlying entry's timestamp (``entry_timestamp``), which
    distinguishes records that share the same two words (father/loss recorded
    on two different datetimes are two rows; father/loss and father/pride on
    the same datetime are also two rows — different emotion). A SEQUENCE
    NUMBER (``seq``, 1-based) is set ONLY on a TRUE collision: two+ rows whose
    (subject, emotion, datetime) are identical. For a non-colliding row
    ``seq`` is None and the address omits it.

    Rows are ordered by (datetime, subject, emotion, claim_id) for stable,
    deterministic output. unprotect records are already folded away (the fold
    only carries effective protects).
    """
    rows: list[dict] = []
    for claim_id, record in fold.items():
        if record.get("action") != "protect":
            continue
        subject = record.get("subject")
        emotion = record.get("emotion")
        if not subject or not emotion:
            # A legacy protect record predating the index (defensive — the
            # build gate requires both, so this only guards hand-built data).
            continue
        rows.append(
            {
                "claim_id": claim_id,
                "subject": subject,
                "emotion": emotion,
                "datetime": record.get("entry_timestamp") or "",
                "seq": None,
                "address": "",  # filled below, after collision detection
                "record": record,
            }
        )

    # Assign sequence numbers ONLY where (subject, emotion, datetime) collide.
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for row in rows:
        key = (row["subject"], row["emotion"], row["datetime"])
        groups.setdefault(key, []).append(row)
    for group in groups.values():
        if len(group) > 1:
            # True collision — number them 1..N, ordered by claim_id for
            # determinism (the records are otherwise indistinguishable).
            for seq, row in enumerate(sorted(group, key=lambda r: r["claim_id"]), start=1):
                row["seq"] = seq
    for row in rows:
        row["address"] = build_address(row["subject"], row["emotion"], row["datetime"], row["seq"])

    # By MOMENT, not text (R9 A, the owner's ruling of 2026-12-01): stamp_key
    # is the Stack's shared (moment, stamp text) key, so "-05:00" and "+00:00"
    # stamps fall in time order; an unreadable or empty stamp sorts first.
    rows.sort(key=lambda r: (*stamp_key(r["datetime"]), r["subject"], r["emotion"], r["claim_id"]))
    return rows


def pull_by_subject(fold: dict[str, dict], subject: str) -> list[dict]:
    """
    Every protected index row whose SUBJECT matches (Policy 2a — pull every
    'father'). ``subject`` is normalized the same way designation normalizes
    it, so the lookup is case/space-insensitive. Returns index rows (address
    + locators), NOT content — surfacing content is the consent gate's job.
    """
    want = normalize_index_word(subject, "subject")
    return [row for row in index_protected(fold) if row["subject"] == want]


def pull_by_emotion(fold: dict[str, dict], emotion: str) -> list[dict]:
    """
    Every protected index row whose EMOTION matches (Policy 2a — pull every
    'loss'). ``emotion`` is normalized like designation. Returns index rows
    (address + locators), NOT content.
    """
    want = normalize_index_word(emotion, "emotion")
    return [row for row in index_protected(fold) if row["emotion"] == want]


# ── The consent gate (Policy 2b) — threshold / open / decline ────────────────
#
# Before delivering coupled content, a caller gets only the THRESHOLD: the two
# words + datetime (+ seq# if present). The threshold names the SHAPE, never
# the content or the stakes prose. The caller then chooses:
#   - OPEN   -> open_record: full content arrives COUPLED to its stakes
#               (fail-closed to the withheld sentinel if stakes unverifiable).
#   - DECLINE -> decline_record: a LEGITIMATE, recorded state, logged to an
#                append-only decline log — not a failure, never raised.
#
# CRITICAL: a threshold that carries content WITHOUT stakes is the exact
# decoupling loophole Policy 1 outlaws. The threshold shape here is built from
# index_protected (which carries no content), and audit_threshold below
# flags any threshold/surface string that leaks protected content decoupled.

DECLINE_ACTIONS = ("decline",)


def default_declines_path() -> Path:
    """The live decline log path. Computed on call, never at import."""
    return provenance.default_chronicle_root() / "protected_declines.jsonl"


def _threshold_from_row(row: dict) -> dict:
    """
    Project an index row to the THRESHOLD shape — the consent surface. Names
    the shape only: subject, emotion, datetime, seq (if a collision), address,
    claim_id (the open handle). Carries NO content and NO stakes prose.
    """
    return {
        "address": row["address"],
        "subject": row["subject"],
        "emotion": row["emotion"],
        "datetime": row["datetime"],
        "seq": row["seq"],
        "claim_id": row["claim_id"],
    }


def list_thresholds(fold: dict[str, dict]) -> list[dict]:
    """
    Every protected record's THRESHOLD (Policy 2b) — the consent surface over
    the whole set. Two words + datetime (+ seq#) + the open handle, NO content,
    NO stakes. The caller picks one to open or decline.
    """
    return [_threshold_from_row(row) for row in index_protected(fold)]


def threshold_for(claim_id: str, fold: dict[str, dict]) -> dict | None:
    """
    The THRESHOLD for one protected record by its claim id, or None if the id
    is not protected. Two words + datetime (+ seq#), NO content, NO stakes.
    """
    for row in index_protected(fold):
        if row["claim_id"] == claim_id:
            return _threshold_from_row(row)
    return None


def open_record(claim_id: str, chronicle_root: str | Path) -> dict:
    """
    OPEN a protected record on consent (Policy 2b): return its full content
    COUPLED to its stakes, in the SAME payload.

    Resolves the claim BARE, then runs couple_or_withhold explicitly (not via
    the coupled resolve_claim path — open is the one full-content surface, so
    it gates here once). Fail-closed falls out for free: an unverifiable
    stakes pointer returns the typed ProtectedStakesUnavailable sentinel
    (content withheld), never bare content.

    Raises:
        ProtectedError: claim_id is not a protected record (open is only for
            the consent gate; a non-protected claim has no threshold to open).
        provenance.ProvenanceError: the claim does not resolve at all.
    """
    root = Path(chronicle_root)
    fold = load_protected_fold(root)
    record = fold.get(claim_id)
    if record is None:
        raise ProtectedError(
            f"claim {provenance.display_id(claim_id)} is not a protected record;"
            " open_record is the consent-gate opener, only for protected claims"
        )
    entry, _file, _location = provenance.resolve_claim(claim_id, root)
    return couple_or_withhold(entry, record, root)


def build_decline_record(
    *,
    claim_id: str,
    declined_by: str,
    reason: str = "",
    timestamp: str | None = None,
) -> dict:
    """
    Build one decline-log record. A decline is a LEGITIMATE recorded state,
    so the record is plain and always builds — the only structural check is a
    claim id shape so the log stays keyed like the rest of the layer.
    """
    return {
        "action": "decline",
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        "claim_id": claim_id,
        "declined_by": declined_by or "",
        "reason": reason or "",
    }


def decline_record(
    claim_id: str,
    chronicle_root: str | Path,
    *,
    declined_by: str = "",
    reason: str = "",
) -> dict:
    """
    DECLINE a protected record at the threshold (Policy 2b): record that an
    instance chose NOT to open it. This is a legitimate, recorded state — it
    is LOGGED (append-only ``protected_declines.jsonl``, parent dir created
    lazily), NEVER raised as an error. Returns the appended record.

    The decline log carries only the claim id + who + why + when — no content,
    no stakes; declining is a choice about the shape, made at the threshold
    before any content is delivered.
    """
    root = Path(chronicle_root)
    record = build_decline_record(claim_id=claim_id, declined_by=declined_by, reason=reason)
    path = root / "protected_declines.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    return record


def load_declines(chronicle_root: str | Path) -> list[dict]:
    """Read all decline-log records in file order. Missing log -> []."""
    return list(provenance._iter_jsonl(Path(chronicle_root) / "protected_declines.jsonl"))


# ── The boot line (Policy 2c) — announce the drawer, never the cards ──────────


def protected_boot_line(chronicle_root: str | Path) -> list[str]:
    """
    The boot-surface announcement (Policy 2c): tell every arriving instance
    that protected records EXIST and how the drawer works — indexed by
    subject/emotion/datetime, openable on consent — WITHOUT surfacing the
    individual cards (the specific subjects/emotions) or any content.

    UNCONDITIONAL by design (unlike the data-gated policy one-liner): the line
    shows even at 0 records, so "the drawer exists" is never a surprise and no
    instance is ambushed by a protected record it didn't know could be there.
    It may show a COUNT and the scheme + how to open — nothing more. It NEVER
    iterates the index rows, so no card (no subject, no emotion) and no content
    can leak through it.

    Returns a small list of lines (the section), ready to extend onto the boot
    ``lines`` list — the server calls it with DEFAULT_ROOT, tests with
    tmp_path. Safe by construction: a missing ledger reads as 0.

    Back-compat wrapper over collect_protected_drawer + render_protected_boot_line
    (Phase 4 collect/render split) — byte-identical to the pre-split behavior.
    """
    return render_protected_boot_line(collect_protected_drawer(chronicle_root))


def collect_protected_drawer(chronicle_root: str | Path) -> int | str:
    """Return the count of designated protected records, or
    PROTECTED_LIST_UNREADABLE when the list could not be read whole.

    Never iterates the index rows — count only, so no card (subject/emotion)
    or content can leak. Safe by construction: a missing ledger reads as 0.
    A list that could not be read is never a zero: any failure of this read
    returns PROTECTED_LIST_UNREADABLE (a word, not a number), which
    render_protected_boot_line states as its own text. It never raises, so
    the drawer announcement cannot break the boot.
    """
    try:
        return len(load_protected_fold(chronicle_root))
    except Exception:
        return PROTECTED_LIST_UNREADABLE


def render_protected_boot_line(count: int | str) -> list[str]:
    """Render the PROTECTED RECORDS drawer boot line from a record count.

    States the count as this read found it and how a protected record travels
    today when the list can be read: its content only together with its
    stakes, or withheld. A list that exists and cannot be read whole (a line
    that does not parse included) is not read as empty: every reader that
    consults it refuses or withholds, and collect_protected_drawer returns
    PROTECTED_LIST_UNREADABLE, which gets its own text here, never a zero.
    Names no tool or step (the drawer tools were retired on 2026-09-06) and
    never a card or content. A zero is not stated as proof of an empty list:
    an absent list also reads as zero.
    """
    if count == PROTECTED_LIST_UNREADABLE:
        body = (
            "  This read could not read the protected list at this root whole. "
            "Until it can be read, the Stack's readers that check entries "
            "against it return none of their content, so that no protected "
            "record is shown without its stakes. Nothing about any record is "
            "shown here. Tell the owner of this Stack: the file is "
            "protected.jsonl under the chronicle folder."
        )
    elif count == 0:
        body = (
            "  The protected list, as read here, names no protected record. "
            "A zero here is what this read found, not proof the list is empty. "
            "If any record is designated, then when the list can be read, the "
            "Stack's readers are built to "
            "return its content only together with its stakes, in the same "
            "payload, and to withhold the content where the stakes do not "
            "verify. Nothing here asks you to act."
        )
    else:
        noun = "record" if count == 1 else "records"
        body = (
            f"  The protected list, as read here, names {count} protected {noun}. "
            "When the list can be read, the Stack's readers are built to return "
            "a protected record's content "
            "only together with its stakes, in the same payload, and to withhold "
            "the content where the stakes do not verify or where a surface shows "
            "only previews. The tools that once listed these records and asked a "
            "reader to choose one are retired, with nothing in their place, and "
            "nothing here asks you to act. Nothing about any record is shown here."
        )
    return [
        "━━━ PROTECTED RECORDS (the coupled drawer) ━━━",
        body,
        "",
    ]


# ── The decoupling audit (spec §5.6 — the primary safeguard) ─────────────────


def audit_decoupling(text: str, chronicle_root: str | Path) -> list[dict]:
    """
    Scan a rendered DERIVATIVE (a summary, a projection, a context-builder
    output string — anything that reaches a model) for the violation: a
    protected record's content present in the text WITHOUT its coupled
    stakes prose (spec §5.6).

    The target is reframed from "did protected content escape" to "did
    protected content escape DECOUPLED from its stakes." This is the honest
    check: it operates on the ACTUAL string that reaches the model, not a
    proxy projection, so it cannot pass while the real output leaks.

    For each protected record in the folded ledger:
      - derive its TRUE content from source (resolve_claim on the chronicle);
      - if that content does NOT appear in ``text`` -> clean for this record
        (covers both "not surfaced at all" and the withheld sentinel, whose
        rendered notice never contains the original content);
      - if the content DOES appear -> its stakes prose MUST also appear in
        ``text``; if the stakes are absent, this is a DECOUPLING VIOLATION.

    Returns a list of violation dicts (EMPTY list == clean):
        {claim_id, domain, reason, stakes_verdict}
    where reason is "content_present_stakes_absent" (the live violation) or
    "content_present_stakes_unloadable" (content leaked AND the stakes can't
    even be loaded to check — strictly worse).

    Note: this audit may read bare protected content from source in order to
    SEARCH for leaks — that is an internal safety scan, not a decoupled
    retrieval surface. It never returns the content.
    """
    root = Path(chronicle_root)
    fold = load_protected_fold(root)
    if not fold or not text:
        return []
    violations: list[dict] = []
    for claim_id, record in fold.items():
        try:
            entry, _file, _location = provenance.resolve_claim(claim_id, root)
        except provenance.ProvenanceError:
            # The protected record's source can't be resolved (edited /
            # quarantined away) — there is no content to leak from it.
            continue
        content = (entry.get("content") or "").strip()
        if not content or content not in text:
            continue  # content not surfaced (or withheld) -> nothing to couple
        stakes_content, verdict = load_stakes(record.get("stakes_archive_id", ""), root)
        if verdict == "verified" and stakes_content and stakes_content.strip() in text:
            continue  # content present AND its stakes present -> coupled, clean
        reason = (
            "content_present_stakes_absent"
            if verdict == "verified"
            else "content_present_stakes_unloadable"
        )
        violations.append(
            {
                "claim_id": claim_id,
                "domain": entry.get("domain", ""),
                "reason": reason,
                "stakes_verdict": verdict,
            }
        )
    return violations


def audit_threshold(text: str, chronicle_root: str | Path) -> list[dict]:
    """
    The threshold-leak check (Policy 2b, security-critical). A THRESHOLD is
    consent-gating: it names the SHAPE (two words + datetime) and must carry
    NEITHER the protected content NOR its stakes prose. So a threshold is held
    to a STRICTER bar than a general derivative: any protected content present
    AT ALL is a violation — even content coupled with its stakes, because a
    threshold should not deliver content before the caller has consented.

    A content-leaking threshold IS the exact decoupling loophole Policy 1
    outlaws (it would hand over the words at the consent surface, before — or
    instead of — the coupling), so the audit treats it as a violation.

    For each protected record in the folded ledger, if its TRUE content or its
    stakes prose appears in ``text``, that record is flagged. Returns a list
    of violation dicts (EMPTY == clean):
        {claim_id, domain, reason}
    where reason is "threshold_leaks_content" or "threshold_leaks_stakes".

    Like audit_decoupling, this reads bare content from source ONLY to search
    for a leak; it never returns the content.
    """
    root = Path(chronicle_root)
    fold = load_protected_fold(root)
    if not fold or not text:
        return []
    violations: list[dict] = []
    for claim_id, record in fold.items():
        try:
            entry, _file, _location = provenance.resolve_claim(claim_id, root)
        except provenance.ProvenanceError:
            continue
        content = (entry.get("content") or "").strip()
        if content and content in text:
            violations.append(
                {
                    "claim_id": claim_id,
                    "domain": entry.get("domain", ""),
                    "reason": "threshold_leaks_content",
                }
            )
            continue
        stakes_content, verdict = load_stakes(record.get("stakes_archive_id", ""), root)
        if verdict == "verified" and stakes_content and stakes_content.strip() in text:
            violations.append(
                {
                    "claim_id": claim_id,
                    "domain": entry.get("domain", ""),
                    "reason": "threshold_leaks_stakes",
                }
            )
    return violations
