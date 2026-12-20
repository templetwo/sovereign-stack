"""The protected-records guard, shared by every door that must hold them back.

MOVED, NOT REWRITTEN (2026-12-07, the Gemini door build). Every name below was
lifted unchanged from bridge/seat_identity.py at version 2.0.3, where it guarded the
bridge's seat-socket path only. It lives here now so that a second process can
run the same guard: the SSE process serves the /gemini/mcp door and cannot
import seat_identity (which pulls in the bridge's session_tokens). The bridge
still calls these names through seat_identity, which re-exports each one as the
SAME object; bridge/tests/test_seat_protected.py passing with its file
unchanged is the proof the move changed nothing.

Four edits were made in the move, and only these:
  1. `chronicle_root()` returns `provenance.default_chronicle_root()`, which
     is the same precedence the seat path used (SOVEREIGN_CHRONICLE, then
     SOVEREIGN_ROOT/chronicle, then ~/.sovereign/chronicle; an empty
     SOVEREIGN_ROOT means the default root), resolved fresh per call.
  2. The owner's words come from `sovereign_stack.owner` (cap, read_owner),
     the reader the bridge's own `owner_text` wraps.
  3. This docstring and the imports.
  4. Layout only: `ruff format` (this folder is linted, bridge/ is not), and a
     `noqa: UP031` on one %-formatted docstring. No statement changed.

One edit was made after the move (the Gemini door tidy-up, 2026-12-07):
the docstring of ProtectedIndexUnreadable says "the owner" where it named the
owner of the first house by name. No statement changed.

The texts of the refusals still say "seat" where they did; they are shown to
the Gemini door's callers as written. Changing a refusal text is a separate
change from moving it.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import logging
import os  # noqa: F401  (kept: the moved section imported it)
import re
from pathlib import Path
from typing import Any

from sovereign_stack.owner import cap, read_owner
from sovereign_stack.provenance import default_chronicle_root

# A bound that is reached says so in the log (round 1 of the Gemini door
# review, 2026-12-07): the size that reached it and the bound, no record text.
logger = logging.getLogger(__name__)

# ── PROTECTED MATERIAL: THE BOUNDARY THE TOOL NAMES DID NOT HOLD ────────────
#
# Codex review 2026-09-06, F1 (P1). The seat gate refused `open_protected_record`
# by name and let `inspect_claim`, `recall_insights` and `archive_exchange`
# return a designated record's body or its archived STAKES through the real
# route. The owner's protected records are reserved to the owner
# (pol_20260831). A seat must never receive one, and "the drawer's dedicated
# tool is denied" was never that guarantee: the drawer is a designation, not a
# door, and every read that can address a claim by id is another way in.
#
# THIS FIX LIVES AT THE BRIDGE AND DOES NOT WAIT FOR THE STACK. Some of the
# behaviour is inherited from the stack's coupled-retrieval model, and that is
# a real argument for fixing it upstream too — but "the other repo will get to
# it" is not a boundary, and this bridge is what admits the seat.
#
# TWO MECHANISMS, because there are two ways to reach a record:
#   (i)  ADDRESSED BY ID   -> refuse the call outright (inspect_claim,
#        archive_exchange). The caller named the thing; there is nothing to
#        filter, only a call to refuse.
#   (ii) RETURNED IN A LIST -> post-filter the response, drop the designated
#        entries, and SAY SO (`withheld_protected`). Silence about a filtered
#        read is the fail-open this house hunts (SOP #2); a filter that hides
#        its own subtraction has only moved the lie.
# The read bound is sovereign_stack.protected.PROTECTED_LIST_MAX_BYTES (one
# value, one place, with its reasons there), applied by the shared reader to
# what it actually reads (2026-12-02; this module carried its own copy before).

# Tools that take a designated id as an ARGUMENT. Refused, never filtered.
PROTECTED_ID_TOOLS = frozenset({"inspect_claim", "archive_exchange"})

# Argument names that can carry a claim id or an archive id into those tools.
_PROTECTED_ID_ARGS = ("claim_id", "archive_id", "id", "ref", "exchange_id")

# The claim-id preimage, reimplemented from sovereign_stack.provenance:
# sha256(timestamp \x1f domain \x1f content).
_CLAIM_FIELD_SEP = "\x1f"
_CLAIM_PREIMAGE_FIELDS = ("timestamp", "domain", "content")


class ProtectedIndexUnreadable(Exception):
    """The designation index could not be read, so nothing can be cleared.

    FAIL CLOSED AND SAY WHY. Without the index the bridge cannot tell a
    protected record from any other, and the only two available defaults are
    "return everything" and "return nothing". For material reserved to the owner
    the second is the only defensible one, so this raises and the seat path
    refuses the affected tools with this reason attached.
    """


def chronicle_root() -> Path:
    """Where the chronicle lives, resolved FRESH, by the stack's own precedence.

    SOVEREIGN_CHRONICLE, then SOVEREIGN_ROOT/chronicle — copied deliberately
    from sovereign_stack.provenance.default_chronicle_root so the bridge and
    the stack can never disagree about WHICH protected.jsonl is the index. A
    guard reading a different file from the one the stack enforces on is not a
    guard.
    """
    return default_chronicle_root()


def protected_index_path() -> Path:
    return chronicle_root() / "protected.jsonl"


def derive_claim_id(entry: Any) -> str | None:
    """The canonical claim id for a chronicle entry, or None if it is not one.

    ⚠ THIS IS A COPY OF UPSTREAM LOGIC AND THEREFORE A DRIFT RISK, WHICH IS WHY
    IT IS NOT THE ONLY SIGNAL THE FILTER USES. If the stack ever changes the
    preimage, a filter resting on this alone would match nothing, silently, and
    protected content would flow — a fail-open inside the fix for a fail-open.
    `_is_protected_entry` therefore ORs three independent signals, and
    tests/test_seat_protected.py re-derives this against the real
    `provenance.derive_claim_id` whenever the stack source is importable.
    """
    if not isinstance(entry, dict):
        return None
    if not any(f in entry for f in _CLAIM_PREIMAGE_FIELDS):
        return None
    parts = []
    for field in _CLAIM_PREIMAGE_FIELDS:
        value = entry.get(field, "")
        if value is None:
            value = ""
        parts.append(value if isinstance(value, str) else str(value))
    return hashlib.sha256(_CLAIM_FIELD_SEP.join(parts).encode("utf-8")).hexdigest()


class ProtectedIndex:
    """The designated claim ids and the archive ids holding their stakes."""

    __slots__ = ("claim_ids", "archive_ids")

    def __init__(self, claim_ids: frozenset[str], archive_ids: frozenset[str]) -> None:
        self.claim_ids = claim_ids
        self.archive_ids = archive_ids

    def __bool__(self) -> bool:
        return bool(self.claim_ids or self.archive_ids)


def load_protected_index() -> ProtectedIndex:
    """Read + fold `protected.jsonl`. Raises ProtectedIndexUnreadable on ANY
    doubt about the file.

    READ FRESH PER REQUEST, like the registry: designating a record must take
    effect immediately, not after a cache window or a restart.

    ONE READER (2026-12-02, the version 2 build-out). Whether the index can
    be read is decided by the Stack's shared strict reader,
    `sovereign_stack.protected.load_protected` (the Descent's rule: absent
    only when lstat finds no entry, so a dangling symlink is unreadable, not
    absent; a regular file opened without blocking; read whole; UTF-8;
    universal-newline lines; every non-blank line an object with a known
    action and a text claim id), and folded by `fold_protected`, so the guard
    and the Stack cannot disagree about which records are designated. Its
    refusal is passed on word for word: it names the file only as
    protected.jsonl under the chronicle folder, never by an absolute path. The
    read bound (PROTECTED_LIST_MAX_BYTES, held on the bytes actually read)
    refuses in the same words. Absent means what the shared reader says it
    means: lstat finds no entry; any other failure to look at the file
    refuses. If the Stack's reader cannot be imported at all, the guard cannot
    be evaluated and it refuses (a bridge with no Stack beside it serves no
    seat call).
    """
    path = protected_index_path()
    try:
        from sovereign_stack import protected as stack_protected
    except Exception as exc:  # noqa: BLE001 - any import failure shuts the guard
        raise ProtectedIndexUnreadable(
            "The protected list (protected.jsonl under the chronicle folder) could not "
            f"be checked: the Stack's reader for it could not be loaded ({type(exc).__name__}). "
            "No entry is returned while the list cannot be read."
        ) from exc
    try:
        records = stack_protected.load_protected(
            path, max_bytes=stack_protected.PROTECTED_LIST_MAX_BYTES
        )
    except stack_protected.ProtectedLedgerUnreadable as exc:
        raise ProtectedIndexUnreadable(str(exc)) from exc
    fold = stack_protected.fold_protected(records)
    archives = {
        str(r["stakes_archive_id"]).strip()
        for r in fold.values()
        if isinstance(r.get("stakes_archive_id"), str) and r["stakes_archive_id"].strip()
    }
    return ProtectedIndex(frozenset(fold), frozenset(archives))


def _id_touches(candidate: Any, designated: frozenset[str]) -> bool:
    """True when `candidate` addresses something in `designated`.

    ⚠ PREFIXES, IN BOTH DIRECTIONS, AND THAT IS NOT PEDANTRY. `inspect_claim`
    resolves "full 64-hex OR a unique prefix", and `load_stakes` re-resolves an
    archive id the same way. An exact-match check would therefore be walked
    straight past by a caller who supplied twelve hex characters — the same
    finding again, one release later. A designated id that is a prefix of the
    candidate is caught too, so a longer-but-related handle cannot slip either.

    Case-insensitive because hex is written both ways.
    """
    if not isinstance(candidate, str):
        return False
    text = candidate.strip().lower()
    if not text:
        return False
    for known in designated:
        low = known.lower()
        if low.startswith(text) or text.startswith(low):
            return True
    return False


def protected_call_refusal(
    tool: str, arguments: Any, index: ProtectedIndex
) -> tuple[str, str] | None:
    """Refuse a seat call that ADDRESSES a designated record. (reason, detail).

    Returns None when the call may proceed. The index is passed IN rather than
    loaded here, so the same read serves this pre-call check and the post-call
    filter: two loads would open a window in which a record is designated
    between the check and the response, and closing that by construction costs
    one parameter.
    """
    if tool not in PROTECTED_ID_TOOLS or not index:
        return None
    designated = index.claim_ids | index.archive_ids
    if not isinstance(arguments, dict):
        return None
    for key in _PROTECTED_ID_ARGS:
        if _id_touches(arguments.get(key), designated):
            return (
                "protected",
                (
                    f"Tool {tool!r} was asked for a record designated protected. "
                    f"{cap(read_owner().whose())} protected records are reserved to "
                    f"{read_owner().object} and are never returned "
                    "to a seat, by any tool, under any id or prefix of one. This "
                    "is not a scope you can be granted."
                ),
            )
    return None


def _is_protected_entry(node: dict, index: ProtectedIndex) -> bool:
    """Three independent signals, ORed. Any one of them withholds.

    1. THE STACK ALREADY SAID SO. `_protected` / `_stakes` / `_stakes_withheld`
       are what sovereign_stack.protected attaches at its own read chokepoint.
       When it has spoken, believe it.
    2. A DECLARED claim_id that touches a designation (prefix-safe).
    3. A DERIVED claim id that touches a designation.

    Three rather than one because each fails in a different direction: (1) is
    absent whenever the stack's chokepoint did not run, (2) is absent whenever
    the caller passed with_ids=false, and (3) breaks silently if the upstream
    preimage ever changes. Only the OR of them is hard to walk past.
    """
    if node.get("_protected") or node.get("_stakes_withheld") or "_stakes" in node:
        return True
    if _id_touches(node.get("claim_id"), index.claim_ids):
        return True
    derived = derive_claim_id(node)
    return bool(derived and derived in index.claim_ids)


# A response big enough to walk forever is a response we refuse to certify.
_FILTER_MAX_NODES = 200_000


def filter_protected(payload: Any, index: ProtectedIndex) -> tuple[Any, int]:
    """Drop every designated entry anywhere in a tool response. (payload, count).

    ⚠ SHAPE-AGNOSTIC ON PURPOSE. The lane names `recall_insights`,
    `season_review` and `thread_get_touches` "and any other read that returns
    entries by claim id" — and an enumerated list of readers is exactly the
    fail-open F1 already demonstrated once: the guard names the doors somebody
    thought of, and the set of doors is open. So this walks the WHOLE response
    of EVERY seat call and drops what it recognises. A response with no
    chronicle entries in it is returned unchanged and costs one walk.

    Entries are DROPPED, not withheld-in-place, and the count is returned so the
    caller can state the subtraction. Returning a redacted stub would leak the
    locator fields (timestamp, domain, the two-word index) that the stack's own
    threshold surface exists to gate.
    """
    if not index:
        return payload, 0
    dropped = 0
    budget = _FILTER_MAX_NODES

    def walk(node: Any) -> Any:
        nonlocal dropped, budget
        budget -= 1
        if budget < 0:
            raise ProtectedIndexUnreadable(
                "the response is too large to certify as free of protected "
                "material; refusing rather than returning an unchecked tail"
            )
        if isinstance(node, dict):
            # HARDENING 2026-12-07 (from the commit review of the move): a
            # record held as the VALUE of a key (inspect_claim answers under
            # `entry`) was walked into and never checked. A value the entry
            # test recognises is replaced by the same stub the top-level
            # branch returns, and counted.
            out = {}
            for k, v in node.items():
                if isinstance(v, dict) and _is_protected_entry(v, index):
                    dropped += 1
                    out[k] = _withheld_stub()
                else:
                    out[k] = walk(v)
            return out
        if isinstance(node, list):
            kept = []
            for item in node:
                if isinstance(item, dict) and _is_protected_entry(item, index):
                    dropped += 1
                    continue
                kept.append(walk(item))
            return kept
        return node

    # A single top-level dict that IS a protected entry (inspect_claim-shaped
    # payloads) is replaced wholesale rather than walked into.
    if isinstance(payload, dict) and _is_protected_entry(payload, index):
        return _withheld_stub(), 1
    return walk(payload), dropped


def _withheld_stub() -> dict:
    """The fixed stub that stands where a designated record was."""
    return {
        "withheld": "protected",
        "note": ("This record is designated protected and is not returned to seat identity."),
    }


# ── TEXT-PRODUCING READS: THE FILTER ABOVE CANNOT SEE THEM ──────────────────
#
# Codex review 2026-09-06, N1 (P1). `filter_protected` recognises ENTRY
# OBJECTS. The stack's `context_retrieve` reads a designated entry, formats the
# first 150 characters of its content into a SENTENCE, and discards the claim
# id and every protection marker with it. What comes back over the wire is a
# string. The walker sees a string, has nothing to match on, and returns it
# unchanged: HTTP 200, `ok:true`, the designated body in the response, and
# `withheld_protected: 0`. Astra reproduced it through the real handler and
# through the actual Stack ASGI `/sse` route.
#
# THE LESSON, AND IT IS THE ONE THIS WHOLE ROUND KEEPS RE-LEARNING: a guard
# that matches on IDENTITY fails the moment something upstream renders the
# content and throws the identity away. Walking the final JSON structure cannot
# establish this invariant, because by the time the JSON exists the thing that
# made it checkable is gone.
#
# SO THE BRIDGE CARRIES THE CONTENT ITSELF. For a tool that can render prose,
# it loads the designated BODIES from the chronicle on disk and removes them
# from the response text. That is a blunt instrument and it is deliberately
# blunt: it does not need to understand any tool's formatting, so a tool that
# renders 150 characters, or 400, or across a line break, is covered by the
# same rule. What it costs is a chronicle scan per text read (measured on the
# live store: 1589 files, 3690 entries, 7.4 MB, 63.5 ms) plus 6.5 ms per 100 KB
# of response, and the risk of over-redaction, which is the safe direction.
#
# ⚠ PROTECTED_BODY_SCAN_MAX_FILES IS A DEADLINE, NOT A CEILING. The live
# chronicle is 1589 shards against a bound of 20,000. When it crosses that, TEXT
# reads begin REFUSING — correctly, but as an outage. Better a known date than a
# surprise: re-measure when the shard count passes roughly 15,000.
#
# FAIL CLOSED AT EVERY EDGE. A designated id whose body cannot be located, a
# body too short to redact without destroying the response, a scan that hits
# its bound, a payload too large to walk — every one of them REFUSES the call.
# A text response this bridge cannot certify is never passed through.

# The window that must appear in the response for a body to count as present.
# Long enough that ordinary prose does not collide by accident, short enough
# that a 150-character excerpt is caught with room to spare.
PROTECTED_BODY_GRAM = 40
# Below this, a "body" is too small to search for without redacting half the
# language. Such a designation REFUSES text reads rather than being ignored.
PROTECTED_BODY_MIN_LENGTH = 8
PROTECTED_BODY_SCAN_MAX_BYTES = 64 * 1024 * 1024
PROTECTED_BODY_SCAN_MAX_FILES = 20_000
PROTECTED_BODIES_MAX_BYTES = 4 * 1024 * 1024
PROTECTED_TEXT_MAX_BYTES = 4 * 1024 * 1024
WITHHELD_MARK = "[withheld: protected]"

# ⚠ BODIES ARE COLLECTED BY EXCLUSION, NOT BY AN ALLOWLIST — and that reversal
# is N1's own lesson applied to N1's own fix. An enumerated list of body fields
# is a list of the doors somebody thought of, and the set of doors is open: the
# first draft here listed nine names, and a live designated record carries
# `emotion_note` (248 characters of lived material), which was not among them.
# The record would have resolved, contributed only its `content`, and the note
# would have gone out in rendered prose with `withheld_protected` counting the
# other half.
#
# So every string value in the entry is a body UNLESS its key is a LABEL. The
# label list is short, closed, and about identity rather than content:
# redacting a domain would strip domain names out of ordinary output, and
# over-redaction that destroys a response is its own kind of failure. A field
# nobody has classified is treated as content, which is the safe side.
_METADATA_FIELDS = frozenset(
    {
        "timestamp",
        "occurred_at",
        "entry_timestamp",
        "domain",
        "layer",
        "vantage",
        "intensity",
        "emotional_intensity",
        "observed_emotion",
        "emotion_source",
        "truth_basis",
        "claim_id",
        "id",
        "ref",
        "supersedes",
        "superseded_by",
        "session_id",
        "source_instance",
        "thread",
        "thread_id",
        "verified_by",
        "action",
        "designated_by",
        "stakes_archive_id",
        "subject",
        "by",
        "reason",
        "status",
    }
)


def _entry_bodies(entry: dict) -> list[str]:
    """Every content-bearing string in an entry, longest first."""
    out = [
        value
        for key, value in entry.items()
        if key not in _METADATA_FIELDS
        and isinstance(value, str)
        and len(value) >= PROTECTED_BODY_MIN_LENGTH
    ]
    out.sort(key=len, reverse=True)
    return out


class ProtectedBodiesUnavailable(Exception):
    """The designated bodies could not be assembled, so no text can be certified."""


def _iter_chronicle_files(root: Path):
    """The shards the stack itself scans: insights/ and _quarantine_*/."""
    yield from sorted(root.glob("insights/**/*.jsonl"))
    yield from sorted(root.glob("_quarantine_*/**/*.jsonl"))


def load_protected_bodies(index: ProtectedIndex) -> tuple[str, ...]:
    """Every designated record's body text, read from the chronicle on disk.

    Raises ProtectedBodiesUnavailable when ANY designated id cannot be resolved
    to a body, when a body is too short to search for, or when the scan hits a
    bound. An empty designation index yields an empty tuple and costs nothing.

    ⚠ WHY "NOT FOUND" IS A REFUSAL AND NOT AN EMPTY ANSWER. If a designated id
    does not resolve here, one of two things is true: the record is genuinely
    gone, or this scan cannot see where it lives. The bridge cannot tell those
    apart, and the second one is a guard reporting "nothing to withhold" about
    a record it simply failed to reach — the read-side fail-open in its purest
    form. So it refuses and says which id.
    """
    if not index.claim_ids:
        return ()

    root = chronicle_root()
    wanted = set(index.claim_ids)
    found: dict[str, list[str]] = {}
    scanned_bytes = 0
    scanned_files = 0

    for path in _iter_chronicle_files(root):
        scanned_files += 1
        if scanned_files > PROTECTED_BODY_SCAN_MAX_FILES:
            raise ProtectedBodiesUnavailable(
                f"the chronicle scan passed {PROTECTED_BODY_SCAN_MAX_FILES} files "
                "without resolving every designated record"
            )
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ProtectedBodiesUnavailable(
                f"a chronicle shard could not be read ({path.name}: {exc})"
            ) from exc
        scanned_bytes += len(raw)
        if scanned_bytes > PROTECTED_BODY_SCAN_MAX_BYTES:
            raise ProtectedBodiesUnavailable(
                f"the chronicle scan passed {PROTECTED_BODY_SCAN_MAX_BYTES} bytes "
                "without resolving every designated record"
            )
        if not wanted:
            break
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                # A shard line the CHRONICLE cannot parse is not a designation
                # this bridge is losing: claim ids derive from well-formed
                # entries. Skipping here matches the stack's own reader.
                continue
            if not isinstance(entry, dict):
                continue
            cid = derive_claim_id(entry)
            if cid is None or cid not in wanted:
                continue
            found[cid] = (_entry_bodies(entry), sorted(entry))
            wanted.discard(cid)
        if not wanted:
            break

    missing = sorted(set(index.claim_ids) - set(found))
    if missing:
        raise ProtectedBodiesUnavailable(
            "no chronicle entry resolves to designated claim "
            + ", ".join(m[:12] for m in missing)
            + " — the record cannot be located, so a rendered response cannot be "
            "certified free of it"
        )

    out: list[str] = []
    total = 0
    for cid in sorted(found):
        bodies, keys = found[cid]
        # ⚠ RESOLVED IS NOT THE SAME AS SEARCHABLE. A record that was found but
        # yields nothing long enough to look for would otherwise pass through
        # here contributing NOTHING, and the text read would return
        # `withheld_protected: 0` — "I looked and found nothing" wearing the
        # costume of "there is nothing", one layer inside the fix that exists
        # to stop exactly that.
        if not bodies:
            raise ProtectedBodiesUnavailable(
                f"designated claim {cid[:12]} resolves to an entry carrying no "
                f"body of at least {PROTECTED_BODY_MIN_LENGTH} characters "
                f"(fields: {', '.join(keys)}), so a rendered response cannot be "
                "certified free of it"
            )
        for body in bodies:
            total += len(body)
            if total > PROTECTED_BODIES_MAX_BYTES:
                logger.warning(
                    "protected guard: designated bodies reached %d characters, over the "
                    "%d bound; text reads are refused",
                    total,
                    PROTECTED_BODIES_MAX_BYTES,
                )
                raise ProtectedBodiesUnavailable(
                    f"the designated bodies exceed {PROTECTED_BODIES_MAX_BYTES} bytes in total"
                )
            out.append(body)
    return tuple(out)


def load_protected_stakes(index: ProtectedIndex) -> tuple[str, ...]:
    """The STAKES text of every designation that names a stakes archive.

    HARDENING 2026-12-07 (from the commit review of the move). The text
    pass above searches for the bodies of designated chronicle ENTRIES. The
    stakes prose is not in an entry: it lives in the archive layer and the
    Stack attaches it at read time (protected.couple_or_withhold), so a
    renderer that put stakes into prose was invisible to the text pass. A
    caller adds this tuple to the bodies it hands redact_protected_text.

    Resolved and verified by the Stack's own reader (protected.load_stakes:
    full id or unique prefix, sha256 re-checked). FAIL CLOSED, with the same
    care as the bodies: an archive id that does not resolve, does not verify,
    cannot be read, or yields text shorter than PROTECTED_BODY_MIN_LENGTH
    raises ProtectedBodiesUnavailable; the total counts against the same
    PROTECTED_BODIES_MAX_BYTES bound.

    The Gemini door calls it on every read. Since 2026-12-19 the bridge calls
    it too, on its two non-owner paths (a seat on the socket and a scoped
    pass), for every text-producing read, beside load_protected_bodies.
    """
    if not index.archive_ids:
        return ()
    try:
        from sovereign_stack import protected as stack_protected
    except Exception as exc:  # noqa: BLE001 - no reader, nothing can be certified
        raise ProtectedBodiesUnavailable(
            f"the Stack's stakes reader could not be loaded ({type(exc).__name__})"
        ) from exc
    root = chronicle_root()
    out: list[str] = []
    total = 0
    for archive_id in sorted(index.archive_ids):
        try:
            text, verdict = stack_protected.load_stakes(archive_id, root)
        except Exception as exc:  # noqa: BLE001 - an unreadable archive refuses
            raise ProtectedBodiesUnavailable(
                f"the stakes archive {archive_id[:12]} could not be read ({type(exc).__name__})"
            ) from exc
        if text is None or verdict != "verified":
            raise ProtectedBodiesUnavailable(
                f"the stakes archive {archive_id[:12]} is {verdict}, so a rendered "
                "response cannot be certified free of it"
            )
        if len(text) < PROTECTED_BODY_MIN_LENGTH:
            raise ProtectedBodiesUnavailable(
                f"the stakes archive {archive_id[:12]} holds fewer than "
                f"{PROTECTED_BODY_MIN_LENGTH} characters, too short to search for"
            )
        total += len(text)
        if total > PROTECTED_BODIES_MAX_BYTES:
            logger.warning(
                "protected guard: designated stakes reached %d characters, over the "
                "%d bound; reads at the Gemini door are refused",
                total,
                PROTECTED_BODIES_MAX_BYTES,
            )
            raise ProtectedBodiesUnavailable(
                f"the designated stakes exceed {PROTECTED_BODIES_MAX_BYTES} bytes in total"
            )
        out.append(text)
    return tuple(out)


def _grams(body: str) -> frozenset[str]:
    return frozenset(
        body[i : i + PROTECTED_BODY_GRAM] for i in range(len(body) - PROTECTED_BODY_GRAM + 1)
    )


# ── WHITESPACE-INSENSITIVE MATCHING (round 1 of the LM Studio door, 2026-12-11) ─
#
# A renderer that prints a body on one line turns its newlines into spaces, and
# a body of short lines then matches neither rule below: the raw body has "\n"
# where the text has " ", and no 40-character window of the raw body survives.
# Reproduced through `arrive` with the Stack's own withholding off. So every
# run of whitespace (spaces, tabs, newlines, CR, no-break space: Python's \s)
# is read as ONE space, in the body and in the text, before matching, and a hit
# is redacted at its span in the ORIGINAL text.
#
# Set by: this fix. Why: the matching must not depend on how a renderer set the
# line breaks. Measured from: one reproduction (arrive, bodies of five lines
# each under 40 characters); the cost is one extra pass over a text that has any
# whitespace other than single spaces (none when it has none). Reached: nothing
# new is refused; a hit is a redaction like any other.
#
# WHAT THIS STILL DOES NOT CATCH, stated where the matching is: a fragment
# shorter than the 40-character window of a body longer than it (a renderer that
# truncates a copy of a body to a few words, 26 characters seen through
# check_mistakes), and text altered other than in whitespace (entities,
# percent-encoding, base64, normalization, translation, paraphrase). A body whose
# whitespace-collapsed form is under PROTECTED_BODY_MIN_LENGTH is matched raw only.
_WS_RUN = re.compile(r"\s+")
# Whitespace that collapsing would change: anything but a lone space.
_WS_IRREGULAR = re.compile(r"[^\S ]|  ")


def _collapse_ws(text: str) -> str:
    """Runs of whitespace as one space, trimmed. For bodies."""
    return _WS_RUN.sub(" ", text).strip()


def _normalized_forms(
    bodies: tuple[str, ...],
) -> tuple[tuple[str, ...], frozenset[str], bool]:
    """(whitespace-collapsed bodies long enough to search whole, their grams,
    whether any body has whitespace that collapsing changes)."""
    nbodies = tuple(
        dict.fromkeys(
            n for n in (_collapse_ws(b) for b in bodies) if len(n) >= PROTECTED_BODY_MIN_LENGTH
        )
    )
    long_ones = [n for n in nbodies if len(n) >= PROTECTED_BODY_GRAM]
    ngrams = frozenset().union(*(_grams(n) for n in long_ones)) if long_ones else frozenset()
    irregular = any(_WS_IRREGULAR.search(b) for b in bodies)
    return nbodies, ngrams, irregular


def _collapse_with_map(text: str) -> tuple[str, list[int], list[int], list[int]]:
    """The text with every run of whitespace as one space, and what is needed
    to map a span of it back: (collapsed, positions of collapsed runs in the
    collapsed text, their original lengths, prefix sums of the characters each
    removed). A run that is already a single space is not recorded."""
    parts: list[str] = []
    run_pos: list[int] = []
    run_len: list[int] = []
    cursor = 0
    npos = 0
    for m in _WS_RUN.finditer(text):
        lo, hi = m.span()
        parts.append(text[cursor:lo])
        npos += lo - cursor
        parts.append(" ")
        if hi - lo != 1 or text[lo] != " ":
            run_pos.append(npos)
            run_len.append(hi - lo)
        npos += 1
        cursor = hi
    parts.append(text[cursor:])
    prefix: list[int] = []
    total = 0
    for n in run_len:
        total += n - 1
        prefix.append(total)
    return "".join(parts), run_pos, run_len, prefix


def _span_to_original(
    lo: int, hi: int, run_pos: list[int], run_len: list[int], prefix: list[int]
) -> tuple[int, int]:
    """A [lo, hi) span of the collapsed text as a span of the original."""

    def removed_before(i: int) -> int:
        k = bisect.bisect_left(run_pos, i)
        return prefix[k - 1] if k else 0

    start = lo + removed_before(lo)
    last = hi - 1
    k = bisect.bisect_left(run_pos, last)
    if k < len(run_pos) and run_pos[k] == last:
        end = last + removed_before(last) + run_len[k]
    else:
        end = last + removed_before(last) + 1
    return start, end


def _redact_string(
    text: str,
    bodies: tuple[str, ...],
    grams: frozenset[str],
    normalized: tuple[tuple[str, ...], frozenset[str], bool] | None = None,
) -> tuple[str, int]:
    """Replace every designated body, and every long fragment of one. (text, n).

    TWO RULES, because one of them alone leaks:
      * WHOLE-BODY containment, which catches a short body a formatter printed
        in full;
      * ANY %d-character window of a body appearing in the text, which catches
        an excerpt, a truncation, a body reflowed across a line break, or a
        body a formatter split with an ellipsis. Astra's `context_retrieve`
        reproduction is the first case of the second rule.

    Overlapping and adjacent hits merge into ONE replacement, so a paragraph of
    withheld material is one mark rather than a hundred.
    """ % PROTECTED_BODY_GRAM  # noqa: UP031 (moved unchanged from seat_identity)
    if not text or not bodies:
        return text, 0

    spans: list[tuple[int, int]] = []
    # Whole-body containment: a C-speed find per body, cheap at any size.
    for body in bodies:
        start = text.find(body)
        while start != -1:
            spans.append((start, start + len(body)))
            start = text.find(body, start + 1)
    # ⚠ ONE PASS OVER THE TEXT FOR ALL BODIES AT ONCE. The grams of every
    # designated body live in ONE set, so the cost is O(len(text)) no matter
    # how many records are designated — not O(len(text) x bodies). The
    # alternative, searching the text once per body, put a synchronous Python
    # loop proportional to designations x response size inside an async
    # handler, where it blocks every other caller.
    #
    # MEASURED, against the live designation set (5 bodies, 7,895 merged grams):
    # 10 KB of text 0.7 ms, 100 KB 6.5 ms, 1 MB 64 ms. The chronicle scan that
    # produces the bodies is 63.5 ms over the live store. So a text read costs
    # roughly 70 ms more than it did, and PROTECTED_TEXT_MAX_BYTES bounds the
    # tail at about a quarter second.
    if grams and len(text) >= PROTECTED_BODY_GRAM:
        window = PROTECTED_BODY_GRAM
        for i in range(len(text) - window + 1):
            if text[i : i + window] in grams:
                spans.append((i, i + window))
    # The same two rules over the text with whitespace runs collapsed, mapped
    # back to spans of the original. Skipped when collapsing changes nothing.
    nbodies, ngrams, body_irregular = (
        normalized if normalized is not None else _normalized_forms(bodies)
    )
    # Needed when the text OR a body has whitespace that collapsing changes:
    # with neither, the raw rules above already saw everything.
    if nbodies and (body_irregular or _WS_IRREGULAR.search(text)):
        collapsed, run_pos, run_len, prefix = _collapse_with_map(text)
        nspans: list[tuple[int, int]] = []
        for nbody in nbodies:
            start = collapsed.find(nbody)
            while start != -1:
                nspans.append((start, start + len(nbody)))
                start = collapsed.find(nbody, start + 1)
        if ngrams and len(collapsed) >= PROTECTED_BODY_GRAM:
            window = PROTECTED_BODY_GRAM
            for i in range(len(collapsed) - window + 1):
                if collapsed[i : i + window] in ngrams:
                    nspans.append((i, i + window))
        spans.extend(_span_to_original(lo, hi, run_pos, run_len, prefix) for lo, hi in nspans)
    if not spans:
        return text, 0

    spans.sort()
    merged: list[list[int]] = [list(spans[0])]
    for lo, hi in spans[1:]:
        if lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])

    out: list[str] = []
    cursor = 0
    for lo, hi in merged:
        out.append(text[cursor:lo])
        out.append(WITHHELD_MARK)
        cursor = hi
    out.append(text[cursor:])
    return "".join(out), len(merged)


def redact_protected_text(payload: Any, bodies: tuple[str, ...]) -> tuple[Any, int]:
    """Remove designated bodies from every string in a response. (payload, n).

    Raises ProtectedBodiesUnavailable when the payload cannot be certified:
    more text than the bound allows, or a node type that is not JSON and so is
    not something this walker can vouch for. A text response that cannot be
    certified is never returned.
    """
    if not bodies:
        # Nothing designated. The payload is certified by inspection, not by
        # having been walked, and returning it unchanged is honest.
        return payload, 0

    grams: frozenset[str] = (
        frozenset().union(*(_grams(body) for body in bodies if len(body) >= PROTECTED_BODY_GRAM))
        if any(len(b) >= PROTECTED_BODY_GRAM for b in bodies)
        else frozenset()
    )
    normalized = _normalized_forms(bodies)
    seen_bytes = 0
    total = 0

    def walk(node: Any) -> Any:
        nonlocal seen_bytes, total
        if isinstance(node, str):
            seen_bytes += len(node)
            if seen_bytes > PROTECTED_TEXT_MAX_BYTES:
                raise ProtectedBodiesUnavailable(
                    f"the response carries more than {PROTECTED_TEXT_MAX_BYTES} "
                    "bytes of text, more than can be certified free of protected "
                    "material"
                )
            redacted, n = _redact_string(node, bodies, grams, normalized)
            total += n
            return redacted
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        if isinstance(node, tuple):
            return [walk(v) for v in node]
        if node is None or isinstance(node, (bool, int, float)):
            return node
        raise ProtectedBodiesUnavailable(
            f"the response carries a {type(node).__name__}, which this walker "
            "cannot read, so the response cannot be certified free of protected "
            "material"
        )

    return walk(payload), total


# ── WHICH TOOLS RENDER, AND WHICH RETURN ENTRIES ────────────────────────────
#
# Review N1 (a): every allowed tool is classified, the table lives here, and a
# test asserts it covers the published surface EXACTLY and disjointly.
#
# THE RULE THAT DECIDES A ROW, stated so the next person adding a tool has one:
#
#   TEXT       — the response can carry chronicle content that a formatter has
#                already turned into prose. Every READ that can surface a
#                record goes here, including reads that also return structured
#                entries: a tool can do both, and the class is the WORSE case.
#   STRUCTURED — the response cannot carry another record's body at all. In
#                practice that is the WRITES (which echo their own input and a
#                path) and the STATUS/INVENTORY surfaces (which report on the
#                machine, not on the chronicle).
#
# TEXT IS THE DEFAULT AND THE SAFE SIDE. A TEXT tool gets the structural filter
# AND the redaction; a STRUCTURED tool gets the filter only. Misclassifying a
# read as TEXT costs a chronicle scan. Misclassifying it as STRUCTURED is the
# defect this whole finding is about. When in doubt the row says TEXT.
#
# AN UNCLASSIFIED PUBLISHED TOOL IS REFUSED, not defaulted — a tool the stack
# adds tomorrow must not decide its own containment class by being absent.
TOOL_CLASS_STRUCTURED = "structured"
TOOL_CLASS_TEXT = "text"

#
# 2026-12-02, version 2: the ten tools the stack retired that day (the owner's
# ruling R4 as changed by R31) left this table, because a test holds it equal
# to the published surface: get_compaction_stats, get_growth_summary,
# post_fix_verify, get_inheritable_context, recall_reflections, get_my_patterns,
# get_pending_experiments, get_unresolved_uncertainties, get_compaction_context,
# handoff_acted_on_records. The second step of version 2 took comms_channels,
# comms_get_acks and comms_recall out the same way. An unclassified name is
# refused, so un-retiring one means classifying it here again.
TOOL_CLASSES: dict[str, str] = {
    # ── writes: they echo their own input and a path, never another record ──
    "record_insight": TOOL_CLASS_STRUCTURED,
    "record_open_thread": TOOL_CLASS_STRUCTURED,
    "record_learning": TOOL_CLASS_STRUCTURED,
    "record_catch": TOOL_CLASS_STRUCTURED,
    "supersede_insight": TOOL_CLASS_STRUCTURED,
    "handoff": TOOL_CLASS_STRUCTURED,
    "thread_touch": TOOL_CLASS_STRUCTURED,
    "resolve_thread_by_id": TOOL_CLASS_STRUCTURED,
    "spiral_reflect": TOOL_CLASS_STRUCTURED,
    "close_session": TOOL_CLASS_STRUCTURED,
    "spiral_inherit": TOOL_CLASS_STRUCTURED,
    "set_policy": TOOL_CLASS_STRUCTURED,
    "signal_ack": TOOL_CLASS_STRUCTURED,
    "nape_ack": TOOL_CLASS_STRUCTURED,
    # ── status / inventory: about the machine, not about the chronicle ──────
    "heartbeat": TOOL_CLASS_STRUCTURED,
    "connectivity_status": TOOL_CLASS_STRUCTURED,
    "spiral_status": TOOL_CLASS_STRUCTURED,
    "compass_check": TOOL_CLASS_STRUCTURED,
    "my_toolkit": TOOL_CLASS_STRUCTURED,
    "current_policies": TOOL_CLASS_STRUCTURED,
    "signals_summary": TOOL_CLASS_STRUCTURED,
    "nape_summary": TOOL_CLASS_STRUCTURED,
    # ── reads: any of these can surface a record, rendered or not ───────────
    "context_retrieve": TOOL_CLASS_TEXT,  # the reproduction: 150 chars into prose
    "where_did_i_leave_off": TOOL_CLASS_TEXT,
    "arrive": TOOL_CLASS_TEXT,
    "arrive_lineage": TOOL_CLASS_TEXT,
    "season_review": TOOL_CLASS_TEXT,
    "start_here": TOOL_CLASS_TEXT,
    "reflexive_surface": TOOL_CLASS_TEXT,
    "recall_insights": TOOL_CLASS_TEXT,
    "get_open_threads": TOOL_CLASS_TEXT,
    "thread_get_touches": TOOL_CLASS_TEXT,
    "triage_threads": TOOL_CLASS_TEXT,
    "the_ground": TOOL_CLASS_TEXT,
    "descend": TOOL_CLASS_TEXT,  # THE DESCENT renders close bodies as prose
    "self_model": TOOL_CLASS_TEXT,
    "inspect_claim": TOOL_CLASS_TEXT,
    "archive_exchange": TOOL_CLASS_TEXT,
    "check_mistakes": TOOL_CLASS_TEXT,
    "prior_for_turn": TOOL_CLASS_TEXT,
}


def tool_class(tool: str) -> str | None:
    """TOOL_CLASS_TEXT / TOOL_CLASS_STRUCTURED, or None for "not classified"."""
    return TOOL_CLASSES.get(tool)


def unclassified_refusal(tool: str) -> tuple[str, str] | None:
    """Refuse a seat call for a tool whose containment class nobody has decided."""
    if tool_class(tool) is not None:
        return None
    return (
        "tool_not_classified",
        (
            f"Tool {tool!r} is published but is not classified as structured or "
            "text-producing, so this bridge cannot tell whether its response "
            "needs the entry filter alone or also needs designated bodies "
            "removed from rendered prose. An unclassified tool is refused to "
            "seats rather than served under a guess — a tool must not choose "
            "its own containment class by being absent from the table. Add it "
            "to seat_identity.TOOL_CLASSES."
        ),
    )
