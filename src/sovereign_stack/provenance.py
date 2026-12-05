"""
Provenance Module — Claim Identity, Receipts, Supersession (v1.7.0 keystone)

The chronicle's truth layer. Three primitives, all pure logic:

1. **Claim identity** — every insight has a `claim_id` derived on read
   (sha256 over timestamp + domain + content, unit-separated), never
   stored. Edit a historical line and every pointer to it visibly
   dangles: the orphaning IS the tamper-evidence. Full 64-hex is
   canonical; 16-hex is display-only.

2. **Receipts** — `verified_by` grammar for record_insight. A receipt
   pointing at nothing is unrecordable (fail-closed on dangling /
   ambiguous / malformed); a receipt pointing at changed bytes is
   recordable but permanently stamped `mismatch`, so an entry can never
   wear a verification it didn't earn. `claim:` refs stamp `cites`,
   never `verified` — no citation laundering.

3. **Supersession ledger** — append-only supersessions.jsonl is the
   canonical source; the entry's `supersedes` field is a denormalized
   breadcrumb. Fold = latest action per predecessor wins, revokes
   nullify. One successor per predecessor; amend by superseding the
   successor.

No MCP coupling, no directory creation at import — witness.py-style
pure data in, verdicts out. All paths parameterized (defaults point at
~/.sovereign/chronicle). Integration (memory.py / server.py wiring)
lives elsewhere.
"""

import errno
import functools
import hashlib
import json
import os
import re
import socket
import stat
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from . import store_identity
from .instants import _parts as _stamp_parts
from .instants import stamp_key
from .live_store_guard import refuse_if_test_targets_live
from .record_lock import append_only_ledger
from .stack_time import record_stamp

# ── Constants ────────────────────────────────────────────────────────────────

# ASCII unit separator: cannot appear in JSON-decoded chronicle text by
# accident, so ("ab","c") and ("a","bc") can never collide in the preimage.
_FIELD_SEP = "\x1f"

RECEIPT_KINDS = ("archive", "file", "claim", "cmd", "url", "human")
_RECEIPT_ALLOWED_KEYS = {"kind", "ref", "sha256", "note"}

SUPERSESSION_ACTIONS = ("supersede", "revoke", "retire")

CARRY_FORWARD_MAX_CHARS = 500
_PREVIEW_CHARS = 120

# Lived-ground-truth (v1.7.2): vantage values that mark an entry as a
# human-authored lived/attested account rather than a technical claim.
# These are the ONLY vantages exempt from the unreceipted-ground-truth nag
# (nape_daemon + season_review hygiene): the exemption is justified solely by
# HUMAN AUTHORSHIP of an experience that cannot carry an external receipt.
# A model's own read is deliberately NOT here — it belongs in layer=hypothesis,
# not exempt ground_truth. Absent/seat-tag/external vantages are never exempt,
# so nothing dodges a receipt by accident, only by being honestly marked lived.
LIVED_VANTAGES = frozenset({"human_observation", "human_attestation", "witnessed_account"})

_FULL_ID_RE = re.compile(r"^[0-9a-f]{64}$")
_CLAIM_REF_RE = re.compile(r"^[0-9a-f]{1,64}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Legacy text markers from the pre-ledger era ("CORRECTED:", "DEFINITIVE",
# "supersedes ...") — season_review uses these to find supersession
# candidates that were declared in prose before the ledger existed.
LEGACY_MARKER_RE = re.compile(r"CORRECTED|DEFINITIVE|supersedes")


def iso_parseable(raw: str) -> str:
    """`raw` with a trailing `Z` swapped for `+00:00`, FOR PARSING ONLY.

    `datetime.fromisoformat` did not accept the `Z` spelling before CPython
    3.11, so every validator that parsed a caller-supplied ISO string with a
    bare `fromisoformat` refused `2026-06-19T05:18:19Z` on 3.10 — a spelling
    this house emits itself (`post_fix_tools._iso`) and holds live specimens
    of. A refusal is not fail-open, but refusing a correct value is its own
    defect: the caller's only recourse is to rewrite a timestamp they were
    right about.

    THE RETURN VALUE IS FOR THE PARSER, NEVER FOR THE STORE. Callers validate
    with this and keep writing the caller's own string, because `timestamp` is
    in `derive_claim_id`'s preimage: normalizing on the way in would silently
    change the id an entry gets. Nothing else is touched — no lowercase `z`,
    no interior substitution, no whitespace handling.
    """
    if isinstance(raw, str) and raw.endswith("Z"):
        return raw[:-1] + "+00:00"
    return raw


# The partial forms instants' grammar reads but Python 3.11's and 3.12's
# fromisoformat refuse: a bare year and a year-month. read_iso keeps refusing
# them so that it answers on 3.10 exactly what it answers on 3.11 and later.
_COARSER_THAN_A_DAY = frozenset({"year", "month"})
# Whitespace between the time and its zone (an offset or an uppercase "Z").
# Python 3.11's and 3.12's builtin (measured) refuse it after a 1 to 5 digit
# fraction, dot or comma; with no fraction they read exactly ONE of space, tab,
# newline, carriage return, vertical tab or form feed, and refuse two or more,
# or any other whitespace character. read_iso refuses all of those, and also a
# comma fraction of 6 or more digits and any longer or wider gap after a 6+
# digit fraction, which those builtins read (and on 3.11 and later the builtin
# answers first): so it never reads a form the 3.11 and 3.12 builtin refuses,
# and on 3.10 those few longer forms stay refused, as they were before.
_SPACE_BEFORE_ZONE = re.compile(
    r"(?:\.\d{1,5}|,\d+)\s+(?:[+-]\d|Z)|(?:\s{2,}|[^\S \t\n\r\x0b\x0c])(?:[+-]\d|Z)"
)


def read_iso(raw):
    """``datetime.fromisoformat(raw)``, with the same answer on Python 3.10 as
    on 3.11 and later.

    WHY. Python 3.10's ``fromisoformat`` refuses a trailing "Z", a fraction
    that is not 3 or 6 digits, and an offset written "+0000" or "+00"; 3.11
    and later read them. A reader that swallowed that refusal on 3.10 showed
    a raw stamp, sorted by text, or dropped an entry, silently. The stack's
    shared stamp grammar (instants) reads all of those on every interpreter.

    WHAT IT RETURNS, exactly what the builtin returns: the stamp's own wall
    clock with its own offset attached, or a NAIVE datetime when the stamp
    carries no zone. It does not convert to UTC and it does not apply
    instants' zone-less rule (NAIVE_STAMP_TZ): each caller keeps the reading
    of a zone-less stamp it already had. Nothing returned is written back.

    HOW. The builtin first, so wherever the running interpreter's builtin
    reads a stamp the answer is unchanged. Only where it refuses one is the
    shared grammar (instants._parts) asked, and only for forms that 3.11's
    builtin also reads: a lowercase "z", a bare year or year-month,
    whitespace before the offset or "Z" of the kinds _SPACE_BEFORE_ZONE
    names, and surrounding whitespace stay refused, as they are on 3.11 and
    3.12 (that rule also refuses a few longer forms 3.11 reads, so on 3.10
    they stay refused, as before).

    Raises like the builtin: ValueError for a string that is not a stamp,
    TypeError for a value that is not a string."""
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        pass
    parts = None
    if raw == raw.strip() and not raw.endswith("z") and not _SPACE_BEFORE_ZONE.search(raw):
        parts = _stamp_parts(raw)
    if parts is not None:
        wall, precision, zone = parts
        if precision not in _COARSER_THAN_A_DAY:
            return wall if zone is None else wall.replace(tzinfo=zone)
    raise ValueError(f"Invalid isoformat string: {raw!r}")


def default_sovereign_root() -> Path:
    """The live sovereign root. Computed on call, never at import."""
    return Path(os.environ.get("SOVEREIGN_ROOT") or (Path.home() / ".sovereign"))


def default_chronicle_root() -> Path:
    """
    The live chronicle root. Computed on call, never at import.

    Honors SOVEREIGN_CHRONICLE, then SOVEREIGN_ROOT, then ~/.sovereign —
    the same precedence server.py resolves its roots by. Unset, this is
    ~/.sovereign/chronicle exactly as before; set, a test (or a second
    stack) never touches Anthony's lived records.
    """
    override = os.environ.get("SOVEREIGN_CHRONICLE")
    if override:
        return Path(override)
    return default_sovereign_root() / "chronicle"


def default_supersessions_path() -> Path:
    """The live supersession ledger path. Computed on call, never at import."""
    return default_chronicle_root() / "supersessions.jsonl"


# ── The chronicle write lock ─────────────────────────────────────────────────
#
# Serialization has to live in the SYNC layer, held by the code that actually
# touches the bytes. An asyncio.Lock in the dispatcher cannot do this job: it
# unwinds on CancelledError (a client disconnect would release it mid-write),
# and every inline caller — close_session, resolve_thread, a daemon, a CLI —
# bypasses it entirely.
#
# What it protects: chronicle mutators do read-modify-write. record_insight
# reads for dedup then appends; metabolism reads a whole JSONL, mutates, and
# REWRITES it. Once record_insight runs in a worker thread, an append landing
# inside a rewrite's read→write window is silently clobbered — the insight is
# gone. Every mutator takes this lock across its full read-modify-write span,
# so no dispatch path can slip between another's read and its write.
#
# RLock, not Lock: record_insight → append_supersession and resolve_thread →
# record_insight both nest, and a plain Lock would deadlock on itself.
#
# In-process only, and that is enough today: the daemons read the chronicle,
# they never rewrite it (metabolize_daemon writes a report, synthesis_daemon
# and nape_daemon append to their own JSONL). The only whole-file rewriters
# are metabolism's tools, which run in this process. A second PROCESS running
# metabolism against the live chronicle would not be covered — that is a real
# residual risk, and it wants an fcntl lock, not a bigger threading one.
_CHRONICLE_WRITE_LOCK = threading.RLock()


def chronicle_write_lock() -> threading.RLock:
    """The process-wide chronicle write lock. `with chronicle_write_lock():`."""
    return _CHRONICLE_WRITE_LOCK


def under_chronicle_write_lock(fn: Callable) -> Callable:
    """
    Run a whole mutator under the chronicle write lock.

    For the guard-then-append shapes (supersede_insight, link_threads) whose
    critical section is the entire function: they resolve a fold, check it,
    then append against it. Held here, no dispatch path can bypass it.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _CHRONICLE_WRITE_LOCK:
            return fn(*args, **kwargs)

    return wrapper


# ── Exceptions ───────────────────────────────────────────────────────────────


class ProvenanceError(ValueError):
    """Base for provenance failures (malformed ids, refs, params)."""


class ClaimNotFoundError(ProvenanceError):
    """No chronicle entry derives to the requested claim id / prefix."""


class AmbiguousClaimError(ProvenanceError):
    """A claim-id prefix matches more than one distinct claim."""


class ReceiptError(ProvenanceError):
    """A receipt is malformed, dangling, or ambiguous — the write must be rejected."""


class SupersessionError(ProvenanceError):
    """A supersession guard fired (self, cycle, double) or a record is invalid."""


# ── Claim identity ───────────────────────────────────────────────────────────


def _preimage_field(entry: dict, key: str) -> str:
    """
    Field accessor for the claim preimage: absent -> "", None -> "",
    non-string survivors coerced via str() so a malformed historical
    line still derives an id instead of crashing the read path.
    """
    value = entry.get(key, "")
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def derive_claim_id(entry: dict) -> str:
    """
    Derive the canonical claim id for a chronicle entry.

    sha256 over timestamp + US + domain + US + content (US = "\\x1f").
    Tolerant of absent fields (missing -> empty string). Derived on
    read, NEVER stored — annotation fields (layer, retired_by,
    intensity, ...) are outside the preimage, so in-place layer rewrites
    never shift ids, while edits to the identity triple visibly orphan
    every pointer.

    Returns the full 64-hex digest (canonical). Use display_id() for
    the 16-hex human form.
    """
    preimage = (
        _preimage_field(entry, "timestamp")
        + _FIELD_SEP
        + _preimage_field(entry, "domain")
        + _FIELD_SEP
        + _preimage_field(entry, "content")
    )
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


def display_id(claim_id: str) -> str:
    """16-hex display truncation. The full 64-hex remains canonical."""
    return claim_id[:16]


# ── Chronicle scanning & prefix resolution ───────────────────────────────────


def _iter_jsonl(path: Path) -> Iterator[dict]:
    """Yield parsed objects from a JSONL file, skipping blank/corrupt lines."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


def iter_chronicle_entries(chronicle_root: Path) -> Iterator[tuple[dict, Path, str]]:
    """
    Yield (entry, file, location) for every insight line under the
    chronicle root: insights/**/*.jsonl (location "insights") PLUS
    _quarantine_*/**/*.jsonl (location "quarantine") — quarantine-aware
    so claim pointers survive the one sanctioned file-move convention.
    """
    root = Path(chronicle_root)
    scans = [
        ("insights", sorted(root.glob("insights/**/*.jsonl"))),
        ("quarantine", sorted(root.glob("_quarantine_*/**/*.jsonl"))),
    ]
    for location, files in scans:
        for jsonl_file in files:
            for entry in _iter_jsonl(jsonl_file):
                yield entry, jsonl_file, location


def resolve_claim(
    claim_ref: str, chronicle_root: Path, *, couple: bool = False
) -> tuple[dict, Path, str]:
    """
    Resolve a full claim id or unique prefix (git-style) to its entry.

    Scans insights/ and _quarantine_*/ under the chronicle root, deriving
    ids on read. Byte-identical duplicate lines share one claim id and
    resolve to the first occurrence — ambiguity means multiple DISTINCT
    ids match the prefix.

    Args:
        claim_ref: full claim id or unique prefix.
        chronicle_root: the chronicle root.
        couple: protected-source gate (spec §5.4). Default False — the BARE
            read internal machinery relies on (the decoupling audit's own
            content scan, designation, supersedes re-derivation all need the
            real content/id). Set True ONLY for a FULL-CONTENT model-facing
            surface (e.g. inspect_claim's ``entry``): when the resolved entry
            is protected, the returned entry is its coupled-or-withheld form
            (full content + stakes attached, or the fail-closed
            ProtectedStakesUnavailable sentinel). A coupled return must NEVER
            be re-truncated by the caller — a preview of coupled content
            re-decouples it; preview surfaces withhold instead (see
            protected.withhold_preview). protected is imported lazily here to
            avoid the protected->provenance import cycle.

    Returns:
        (entry, file, location) — location is "insights" or "quarantine".
        With couple=True on a protected record, ``entry`` is the coupled /
        withheld form; ``file`` / ``location`` still point at the source.

    Raises:
        ProvenanceError: malformed ref (empty / non-hex / over 64 chars).
        ClaimNotFoundError: nothing derives to this id or prefix.
        AmbiguousClaimError: prefix matches more than one distinct claim.
    """
    ref = (claim_ref or "").strip().lower()
    if not _CLAIM_REF_RE.match(ref):
        raise ProvenanceError(
            f"malformed claim id {claim_ref!r}: expected 1-64 lowercase hex characters"
        )

    matches: dict[str, tuple[dict, Path, str]] = {}
    for entry, jsonl_file, location in iter_chronicle_entries(chronicle_root):
        cid = derive_claim_id(entry)
        if cid.startswith(ref) and cid not in matches:
            matches[cid] = (entry, jsonl_file, location)

    if not matches:
        raise ClaimNotFoundError(f"no chronicle entry matches claim id {claim_ref!r}")
    if len(matches) > 1:
        shown = ", ".join(display_id(cid) for cid in sorted(matches))
        raise AmbiguousClaimError(
            f"claim id prefix {claim_ref!r} matches {len(matches)} claims"
            f" ({shown}); supply more characters"
        )
    entry, jsonl_file, location = next(iter(matches.values()))
    if couple:
        # Lazy import — protected imports provenance at module level, so a
        # top-level import here would cycle. The codebase uses lazy imports
        # for exactly this (cf. server.py boot-surface imports).
        from sovereign_stack import protected as _protected

        fold = _protected.load_protected_fold(chronicle_root)
        entry = _protected.couple_or_withhold_protected(entry, fold, chronicle_root)
    return entry, jsonl_file, location


# ── Bounded filesystem reads (the 2026-07-10 freeze) ─────────────────────────
#
# verify_receipt_at_write used to re-hash a caller-supplied path with an
# unbounded, synchronous read_bytes(). The path was an iCloud dataless stub:
# stat() reported an ordinary regular file, the read blocked forever on
# materialization, and because record_insight is called synchronously from the
# async dispatch on a single-worker event loop, the whole stack wedged behind
# it — heartbeats included. Every hash of bytes that a caller or an index
# points us at now goes through here: classified by stat before anything is
# opened, read in chunks, and bounded by a wall clock at both layers.

STAT_TIMEOUT_SECONDS = 1.0
READ_TIMEOUT_SECONDS = 5.0
_READ_CHUNK_BYTES = 1024 * 1024
# There is deliberately no size cap. The wall clock ALREADY bounds the read —
# a size limit adds no hang protection, it only turns a legitimate receipt into
# a hard write refusal. The entropy program ships raw NDJSON as its primary
# record (house law #7); a 300 MB run file hashes in ~0.1s here, well inside
# READ_TIMEOUT_SECONDS, and must stamp "verified" like any other file. A file
# too slow to hash in the budget degrades to "attested" with a reason — bound
# by TIME, never by size, and never by rejecting the write.

# macOS sets this on a file-provider (iCloud) placeholder whose bytes are not
# on this machine. Opening one triggers a materialization download that can
# block indefinitely. stat() is honest about the flag, so refuse before opening.
_SF_DATALESS = 0x40000000
_ICLOUD_STUB_SUFFIX = ".icloud"


class BoundedIOError(Exception):
    """A bounded filesystem probe or read did not complete inside its budget."""


def _run_bounded(fn: Callable[[], object], timeout: float) -> object:
    """
    Run a blocking filesystem call in a daemon thread; abandon it if it
    outlives `timeout`.

    A wedged open()/read() cannot be cancelled from Python. The thread is a
    daemon so an abandoned one never holds up interpreter exit, and it frees
    itself if the kernel ever answers. What matters is that the CALLER returns.

    Raises:
        BoundedIOError: the call outlived its budget.
        Exception: whatever fn raised, re-raised in the caller's thread.
    """
    box: dict = {}

    def _runner() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 — re-raised in the caller's thread
            box["error"] = exc

    worker = threading.Thread(target=_runner, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise BoundedIOError(f"did not complete within {timeout:g}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def classify_file_target(path: Path) -> str | None:
    """
    Stat-only hazard classification for a path we are about to hash.

    Returns None when the path is a plain, local, in-budget regular file;
    otherwise a short reason naming the hazard class. Nothing is opened —
    stat answers for FIFOs, devices, directories, symlink loops and dataless
    placeholders without triggering the block that opening them would cause.

    Raises:
        BoundedIOError: the stat itself never answered (wedged mount).
    """
    if path.name.endswith(_ICLOUD_STUB_SUFFIX):
        return "dangling — iCloud placeholder stub, not the file itself"

    def _probe() -> tuple[os.stat_result | None, str | None]:
        try:
            return os.stat(path), None
        except FileNotFoundError:
            return None, "dangling — file does not exist"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, "dangling — symlink loop"
            return None, f"dangling — file is unstattable ({exc.strerror or exc})"

    st, reason = _run_bounded(_probe, STAT_TIMEOUT_SECONDS)  # type: ignore[misc]
    if reason is not None:
        return reason
    if not stat.S_ISREG(st.st_mode):
        return "dangling — not a regular file (directory, fifo, socket or device)"
    # st_flags is absent on Linux and None on a stat_result built without the
    # platform extras — neither is a dataless flag, both must not blow up here.
    if (getattr(st, "st_flags", 0) or 0) & _SF_DATALESS:
        return "dangling — dataless placeholder; the bytes are not on this machine"
    return None


def hash_file_bounded(path: Path) -> str:
    """
    sha256 a regular file in chunks under a wall clock.

    Two layers, because they catch different failures: the inner deadline
    aborts a slow-but-progressing read cooperatively (the thread exits); the
    outer bound catches a read that never progresses at all — an open() that
    blocks on materialization returns nothing to check a deadline against.

    Assumes classify_file_target has already cleared the path.

    Raises:
        BoundedIOError: the hash did not complete inside the budget.
        OSError: the file could not be opened or read.
    """

    def _hash() -> str:
        digest = hashlib.sha256()
        deadline = time.monotonic() + READ_TIMEOUT_SECONDS
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                if time.monotonic() > deadline:
                    raise BoundedIOError(f"read did not complete within {READ_TIMEOUT_SECONDS:g}s")
        return digest.hexdigest()

    return _run_bounded(_hash, READ_TIMEOUT_SECONDS + 0.5)  # type: ignore[return-value]


# The outer wall clock's margin over the inner read deadline in
# hash_file_stamps_bounded. WHO: copied on 2026-12-02 (version 2, Task 10)
# from hash_file_bounded's own `READ_TIMEOUT_SECONDS + 0.5`, which carries no
# comment and dates from the 2026-07-10 freeze fix. WHY: the outer bound must
# sit a little past the inner deadline, so that a read that is progressing
# stops on the inner deadline with its own message, and only a read that never
# progresses at all (an open() blocked on materialization) is cut off by the
# outer one. MEASURED FROM: nothing; it was not measured, here or (as far as
# the code says) where it was copied from. WHEN REACHED: _run_bounded raises
# BoundedIOError, and verify_receipt_at_write stamps the receipt "attested"
# with unverified_reason "file could not be hashed (...)", never "verified".
HASH_OUTER_MARGIN_SECONDS = 0.5


class FileStamps(NamedTuple):
    """What one bounded read of a file establishes (version 2, Task 10).

    sha256: the digest of the bytes read. byte_len: how many bytes were read.
    git_blob: sha1 over ``b"blob <len>\\0" + bytes``, the id git gives the
    same bytes (``git hash-object --no-filters``), or None when the length the
    file reported at open is not the length that was read (it changed under
    the read, so no header written up front can be right).
    """

    sha256: str
    byte_len: int
    git_blob: str | None


def hash_file_stamps_bounded(path: Path) -> FileStamps:
    """
    sha256, byte length and git blob id of a regular file, in ONE read.

    One read, not three: a second pass would let the file change between the
    digest and the stamps, and the stamps would then describe other bytes than
    the digest does. The same two bounds as hash_file_bounded (the inner
    deadline and the outer wall clock) and the same assumptions: the caller
    has already cleared the path with classify_file_target.

    The blob header needs the length before the bytes, so it is taken from
    fstat on the open handle; if the bytes read do not add up to it, git_blob
    is None rather than a wrong id.

    Raises:
        BoundedIOError: the read did not complete inside the budget.
        OSError: the file could not be opened or read.
    """

    def _hash() -> FileStamps:
        digest = hashlib.sha256()
        deadline = time.monotonic() + READ_TIMEOUT_SECONDS
        with open(path, "rb") as handle:
            announced = os.fstat(handle.fileno()).st_size
            # sha1 is git's object id, used here only to NAME bytes as git
            # names them, never as a security check (sha256 above is that).
            blob = hashlib.sha1(b"blob %d\x00" % announced, usedforsecurity=False)
            read = 0
            while True:
                chunk = handle.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                blob.update(chunk)
                read += len(chunk)
                if time.monotonic() > deadline:
                    raise BoundedIOError(f"read did not complete within {READ_TIMEOUT_SECONDS:g}s")
        return FileStamps(digest.hexdigest(), read, blob.hexdigest() if read == announced else None)

    return _run_bounded(_hash, READ_TIMEOUT_SECONDS + HASH_OUTER_MARGIN_SECONDS)  # type: ignore[return-value]


def in_git_repository(path: Path) -> bool:
    """
    True when ``path`` sits inside a git repository: some folder from its own
    up to the filesystem root holds an entry named ``.git``, a directory (an
    ordinary clone) or a file (a worktree or a submodule). No git is run.

    The walk is as long as the path is deep and no longer; it stats one name
    per folder. It runs under the stat wall clock (STAT_TIMEOUT_SECONDS, set
    for the 2026-07-10 freeze: a stat on a wedged mount never answers), and a
    walk that does not finish raises BoundedIOError, which the caller reports
    in the receipt rather than guessing.

    Raises:
        BoundedIOError: the walk did not finish inside the stat budget.
    """

    def _walk() -> bool:
        start = Path(os.path.abspath(path))
        return any(os.path.lexists(folder / ".git") for folder in start.parents)

    return bool(_run_bounded(_walk, STAT_TIMEOUT_SECONDS))


def file_mtime_bounded(path: Path) -> float:
    """
    A file's modification time (epoch seconds) under the stat wall clock.

    Re-verify reads it to tell a file that moved on after its receipt was
    checked from one whose bytes were replaced under an older mtime. Same
    bound as classify_file_target: a stat on a wedged mount never answers.

    Raises:
        BoundedIOError: the stat did not answer inside its budget.
        OSError: the file could not be stat'd.
    """
    return _run_bounded(lambda: os.stat(path).st_mtime, STAT_TIMEOUT_SECONDS)  # type: ignore[return-value]


def read_blob_bounded(path: Path) -> tuple[str | None, str | None]:
    """
    Read an archive-indexed blob as utf-8 under the same bounds.

    (content, None) when the bytes came back; (None, verdict) when they did
    not, where verdict is "missing" (the blob is gone or unopenable) or
    "unreadable" (a hazard class, or the read never finished — a dataless or
    wedged ~/.sovereign blocks the loop exactly like a caller's bad path did).

    The archive layer's paths come from its own index rather than from a
    caller, which makes them trustworthy but not fast: same disks, same
    hazard, same bound. Never raises, never blocks past the budget.
    """
    try:
        hazard = classify_file_target(path)
    except BoundedIOError:
        return None, "unreadable"
    if hazard is not None:
        return None, "missing" if "does not exist" in hazard else "unreadable"

    def _read() -> str:
        return path.read_text(encoding="utf-8")

    try:
        return _run_bounded(_read, READ_TIMEOUT_SECONDS), None  # type: ignore[return-value]
    except BoundedIOError:
        return None, "unreadable"
    except OSError:
        return None, "missing"


# ── File receipt refs that cannot survive (design C3) ────────────────────────
#
# A file receipt promises that a later reader can re-hash the bytes it names. A
# ref into one of these places breaks that promise by WHERE it points, so it is
# refused at write with the rule named, instead of landing and dangling later.
# Measured 2026-10-21: eleven scratchpad refs, all missing; four receipts
# dangling in the plugin cache; two hashing an env-named file.

# Cleared by the OS, and by the harness, whose scratchpads live there. On macOS
# /tmp is a symlink to /private/tmp; on Linux /tmp is the directory itself.
SCRATCH_ROOTS = (Path("/private/tmp"), Path("/tmp"))

# Under the account's home. The harness replaces a plugin version by deleting
# the old one, with no trash.
_PLUGIN_CACHE = Path(".claude") / "plugins" / "cache"

# socket.gethostname() on the Mac Studio starts with this (measured 2026-10-22:
# exactly "mac-studio").
_STUDIO_HOSTNAME_PREFIX = "mac-studio"

# The configured host label. A Studio whose hostname stops starting with the
# prefix above (macOS can replace a derived hostname with a network-supplied
# one) still answers to its label when the service environment sets this to
# store_identity.STUDIO_HOST_LABEL. Unset by default: the hostname decides.
HOST_LABEL_ENV = "SOVEREIGN_HOST_LABEL"


def _this_host_is_the_studio() -> bool:
    """
    Whether the machine running this code is the one a ``studio:`` tag names.

    Read on every call: the hostname starts with the Studio's prefix, or the
    configured host label equals the Studio's label. The label alone never
    decides it. store_identity.STUDIO_HOST_LABEL is a constant, identical on
    every machine, so comparing a ref's tag with it is true for every
    ``studio:`` ref everywhere (store_identity's own warning).
    """
    if socket.gethostname().startswith(_STUDIO_HOSTNAME_PREFIX):
        return True
    return os.environ.get(HOST_LABEL_ENV, "").strip() == store_identity.STUDIO_HOST_LABEL


def _strip_host_tag(ref: str) -> str:
    """
    ``ref`` without a leading ``studio:`` tag, refused when the tag names
    another machine.

    The tag is the house's spelling for a path on the Mac Studio in a record
    other machines read (``studio:~/...``). A receipt is checked against bytes
    on the machine that records it, so a tagged ref is usable only there; on
    any other host, hashing ``~/...`` would read a different machine's file.

    Raises:
        ReceiptError: the tag names another host, or no path follows it.
    """
    tag = f"{store_identity.STUDIO_HOST_LABEL}:"
    if not ref.startswith(tag):
        return ref
    if not _this_host_is_the_studio():
        raise ReceiptError(
            f"refused by the host-tag rule: the ref is tagged {tag!r} (the Mac Studio) "
            f"but this host is {socket.gethostname()!r}, and a file receipt is checked "
            "against bytes on the machine that records it. Record it on the Studio; "
            f"where the Studio's hostname has changed, set {HOST_LABEL_ENV}="
            f"{store_identity.STUDIO_HOST_LABEL} in its service environment."
        )
    bare = ref[len(tag) :].strip()
    if not bare:
        raise ReceiptError(f"refused by the host-tag rule: no path follows the {tag!r} tag")
    return bare


def _resolved_within_budget(path: Path) -> Path:
    """
    ``path.resolve()`` under the stat wall clock; the lexical absolute path
    when it cannot finish.

    resolve() lstats and readlinks every component of a caller-supplied path,
    the class of call that froze the stack on 2026-07-10 when one never
    answered. A resolve that does not finish is not the caller's error (the
    same reading preflight_file_receipt gives a stat that never answers): the
    rules then read the spelled path, and the write's own stat degrades the
    receipt to "attested" downstream. A symlink loop (RuntimeError on Python
    3.10 to 3.12) falls back the same way, and classify_file_target refuses it
    as a loop, exactly as before this check existed.
    """
    try:
        return _run_bounded(path.resolve, STAT_TIMEOUT_SECONDS)  # type: ignore[return-value]
    except (BoundedIOError, OSError, RuntimeError):
        return Path(os.path.abspath(path))


def plugin_cache_roots() -> tuple[Path, ...]:
    """
    The plugin cache as spelled under ``~`` and as resolved (``~/.claude`` may
    itself be a symlink), read at call time.

    Locating it is a bounded resolve() under the account's home, and the
    answer is the same for every ref. validate_file_ref locates it on each call
    unless handed this tuple; a caller that checks many refs in one pass
    (season_review's re-verify, inspect_claim's live re-check) locates it once
    and passes it in, so a wedged home costs one stat budget per pass, not one
    per receipt.
    """
    spelled = Path("~").expanduser() / _PLUGIN_CACHE
    return tuple(dict.fromkeys((spelled, _resolved_within_budget(spelled))))


def _unsurvivable_reason(path: Path, plugin_caches: tuple[Path, ...]) -> str | None:
    """The rule ``path`` breaks, worded for the refusal, or None.

    Containment is by path components (Path.is_relative_to), never a string
    prefix, so /tmpfoo is not under /tmp."""
    for root in SCRATCH_ROOTS:
        if path.is_relative_to(root):
            return (
                f"refused by the scratch-path rule: {path} is under {root}, which the OS "
                "and the harness clear, so this receipt would dangle. Keep the evidence "
                "somewhere durable (a lane dir, the repo) and cite that copy."
            )
    for root in plugin_caches:
        if path.is_relative_to(root):
            return (
                f"refused by the plugin-cache rule: {path} is under {root}, whose old "
                "versions the harness deletes without trash, so this receipt would "
                "dangle. Copy the file somewhere durable and cite that copy."
            )
    name = path.name.lower()
    if name.endswith(".env") or ".env." in name:
        return (
            f"refused by the env-named rule: {path.name!r} is an env-named file (its "
            "name ends in .env or contains .env.); env files hold credentials, and a "
            "receipt must not point at one."
        )
    return None


def _checked_file_ref(ref: str, plugin_caches: tuple[Path, ...] | None = None) -> tuple[str, Path]:
    """
    validate_file_ref, also returning the bare ref: whitespace-trimmed, with a
    ``studio:`` tag naming this host stripped. verify_receipt_at_write stores
    it only when a tag was stripped; any other ref is stored exactly as given.
    """
    if not isinstance(ref, str) or not ref.strip():
        raise ReceiptError("a file receipt ref must be a non-empty string")
    bare = _strip_host_tag(ref.strip())
    path = Path(bare).expanduser()
    if plugin_caches is None:
        plugin_caches = plugin_cache_roots()
    # Spelled AND resolved: a lane symlink into /private/tmp breaks the promise
    # by its target (Review Focus 3: refused by its resolved path, not its
    # spelled one), and a ref spelled under /tmp dangles when /tmp is cleared
    # even if the link there points somewhere durable.
    for candidate in dict.fromkeys((Path(os.path.abspath(path)), _resolved_within_budget(path))):
        reason = _unsurvivable_reason(candidate, plugin_caches)
        if reason is not None:
            raise ReceiptError(reason)
    return bare, path


def validate_file_ref(ref: str, *, plugin_caches: tuple[Path, ...] | None = None) -> Path:
    """
    The path a ``file`` receipt's bytes are read from, or a refusal naming the
    rule the ref breaks (design C3).

    Refused, with the rule named, when the path as spelled or as resolved is:
      - under /private/tmp or /tmp (SCRATCH_ROOTS): the scratch-path rule;
      - under ~/.claude/plugins/cache: the plugin-cache rule;
      - a file whose basename ends in ``.env`` or contains ``.env.``
        (case-insensitive): the env-named rule.

    A ref beginning ``studio:`` (store_identity.STUDIO_HOST_LABEL plus a
    colon) is accepted, with the tag stripped, when this host is the Studio:
    ``socket.gethostname()`` starts with ``mac-studio``, or the configured
    host label (``SOVEREIGN_HOST_LABEL``) is the Studio's. On any other host it
    is refused under the host-tag rule.

    Only the rules: whether the file exists, is a regular file, or hashes in
    budget is still classify_file_target's and hash_file_bounded's to say. The
    rules open nothing, though their resolve() lstats the path's components.
    Called by both write-time entry points (preflight_file_receipt and
    verify_receipt_at_write) before either reads the file, and by both
    read-time re-hash sites (season_review's re-verify and inspect_claim's
    live re-check) before either re-hashes a stored receipt.

    Args:
        ref: the receipt's ref, as given or as stored.
        plugin_caches: plugin_cache_roots(), located once by a caller that
            checks many refs in one pass; None (the default) locates it here.

    Returns:
        The ref, tag stripped, with ``~`` expanded: the path to hash. Not
        resolved, so the hazard classification reads the path as spelled, as
        it did before this check existed.

    Raises:
        ReceiptError (a ValueError): naming the rule.
    """
    return _checked_file_ref(ref, plugin_caches)[1]


def preflight_file_receipt(receipt: dict, position: int | None = None) -> None:
    """
    Reject hazard-class file receipts BEFORE the write does any work.

    Runs beside validate_receipt_shape in record_insight, so a receipt
    pointing at a fifo, a device, a directory or a dataless placeholder never
    reaches the dedup check, the ledger, or the hash. Size is NOT a hazard —
    a big file that hashes fast is a legitimate receipt.

    A stat that never answers is NOT rejected here — a wedged mount is not
    the caller's error, and verify_receipt_at_write degrades it honestly to
    "attested". Only definitive hazards raise.

    Raises:
        ReceiptError: naming the offending receipt.
    """
    if not isinstance(receipt, dict) or receipt.get("kind") != "file":
        return
    ref = receipt.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        return
    try:
        path = validate_file_ref(ref)
    except ReceiptError as exc:
        raise ReceiptError(f"{_receipt_name(receipt, position)}: {exc}") from exc
    try:
        hazard = classify_file_target(path)
    except BoundedIOError:
        return
    if hazard is not None:
        raise ReceiptError(f"{_receipt_name(receipt, position)}: {hazard}")


# ── Receipt grammar ──────────────────────────────────────────────────────────


def _receipt_name(receipt: object, position: int | None = None) -> str:
    """Human-legible handle for the offending receipt in error messages."""
    pos = f"receipt #{position} " if position is not None else "receipt "
    if isinstance(receipt, dict) and receipt.get("ref"):
        return f"{pos}{receipt.get('kind', '?')}:{receipt['ref']}"
    return f"{pos}{json.dumps(receipt, default=str)[:120]}"


def validate_receipt_shape(receipt: object, position: int | None = None) -> dict:
    """
    Validate a receipt against the grammar {kind, ref, sha256?, note?}.

    Fail-closed: unknown kinds, missing/empty ref, missing sha256 on
    file-kind, and ANY key outside the grammar are rejected — in
    particular a caller-supplied "checked_at_write" is a forged stamp
    and is unrecordable by construction.

    Returns the receipt (unchanged) for chaining.

    Raises:
        ReceiptError: naming the offending receipt.
    """
    name = _receipt_name(receipt, position)
    if not isinstance(receipt, dict):
        raise ReceiptError(f"{name}: receipt must be a dict {{kind, ref, sha256?, note?}}")
    extra = set(receipt) - _RECEIPT_ALLOWED_KEYS
    if extra:
        raise ReceiptError(
            f"{name}: unknown receipt key(s) {sorted(extra)} — stamps are write-time only"
        )
    kind = receipt.get("kind")
    if kind not in RECEIPT_KINDS:
        raise ReceiptError(f"{name}: unknown receipt kind {kind!r} (valid: {RECEIPT_KINDS})")
    ref = receipt.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ReceiptError(f"{name}: receipt ref must be a non-empty string")
    sha256 = receipt.get("sha256")
    if kind == "file" and sha256 is None:
        raise ReceiptError(f"{name}: file receipts require sha256 (64-hex of the file bytes)")
    if sha256 is not None and (not isinstance(sha256, str) or not _SHA256_RE.match(sha256)):
        raise ReceiptError(f"{name}: sha256 must be 64 lowercase hex characters")
    note = receipt.get("note")
    if note is not None and not isinstance(note, str):
        raise ReceiptError(f"{name}: note must be a string")
    return receipt


def _read_archive_index(chronicle_root: Path) -> list[dict]:
    """Read archives/index.jsonl provenance records (file order)."""
    return list(_iter_jsonl(Path(chronicle_root) / "archives" / "index.jsonl"))


def verify_archive_ref(ref: str, chronicle_root: Path) -> str:
    """
    Re-hash an archived exchange against its index record.

    Replicates the archive layer's recall_exchange integrity check
    (memory.py): resolve full id or unique prefix in archives/index.jsonl,
    read the bytes at the recorded path, recompute sha256 over the
    utf-8 text, compare to the indexed hash.

    Returns one of "verified" | "mismatch" | "missing" | "unreadable" |
    "ambiguous" | "unknown" — same vocabulary as recall_exchange.
    "unreadable" means the bytes could not be read inside the wall clock
    (see read_blob_bounded): never treat it as a verification.
    """
    records = _read_archive_index(chronicle_root)
    matches = [r for r in records if r.get("archive_id", "").startswith(ref)]
    if not matches:
        return "unknown"
    exact = [r for r in matches if r.get("archive_id") == ref]
    if exact:
        record = exact[-1]
    elif len({r.get("archive_id") for r in matches}) > 1:
        return "ambiguous"
    else:
        record = matches[-1]

    content, verdict = read_blob_bounded(Path(record.get("path", "")))
    if content is None:
        return verdict
    recomputed = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return "verified" if recomputed == record.get("sha256") else "mismatch"


def verify_receipt_at_write(
    receipt: dict, chronicle_root: Path, position: int | None = None
) -> dict:
    """
    Validate one receipt and stamp its write-time verdict.

    Semantics (spec section 2 — reject dangling, record mismatch):
      - archive: re-hash via the archive index. unknown/ambiguous/missing
        bytes -> REJECTED (a receipt pointing at nothing is unrecordable);
        resolvable -> stamped "verified" | "mismatch".
      - file: requires sha256; a ref that cannot survive (validate_file_ref:
        scratch path, plugin cache, env-named file, or a studio: tag naming
        another host) -> REJECTED with the rule named, before anything is
        read; missing file / hazard class (fifo, device, directory, dataless
        placeholder) -> REJECTED; present -> re-hashed under a wall clock
        (chunked) -> "verified" | "mismatch". Size is not a hazard: a 300 MB
        run file that hashes inside the budget verifies.
      - claim: resolved against insights/ + quarantine; dangling or
        ambiguous -> REJECTED; resolvable -> stamped "cites", NEVER
        "verified" (a citation is not a verification).
      - cmd / url / human: stamped "attested" (no live check at write).

    Degradation (the 2026-07-10 freeze): when the bytes exist but cannot be
    read inside the wall clock — a wedged mount, a stat that never answers —
    the receipt is stamped "attested" with an "unverified_reason", NOT
    "verified", and the write proceeds. Three ways to get this wrong, all
    worse: hanging (froze the stack), rejecting the whole write (a slow disk
    is not the author's error), and stamping "verified" without hashing
    (would corrupt provenance itself — the one thing this module exists to
    prevent). "attested" already means "nobody re-checked this", which is
    exactly what is true.

    Returns a COPY of the receipt with "checked_at_write" added (and
    "unverified_reason" when degraded); the input dict is never mutated. A
    file ref whose studio: tag named this host is stored bare (the tag
    stripped); every other ref is stored exactly as given.

    Raises:
        ReceiptError: naming the offending receipt.
    """
    validate_receipt_shape(receipt, position)
    name = _receipt_name(receipt, position)
    kind = receipt["kind"]
    ref = receipt["ref"].strip()

    unverified_reason: str | None = None
    stored_ref: str | None = None
    file_stamps: FileStamps | None = None

    if kind == "archive":
        verdict = verify_archive_ref(ref, chronicle_root)
        if verdict == "unknown":
            raise ReceiptError(f"{name}: dangling — no archive record matches this id")
        if verdict == "ambiguous":
            raise ReceiptError(f"{name}: ambiguous archive id prefix; supply more characters")
        if verdict == "missing":
            raise ReceiptError(
                f"{name}: dangling — index record exists but the bytes are gone from disk"
            )
        if verdict == "unreadable":
            stamp = "attested"
            unverified_reason = "archive bytes could not be read within the wall clock"
        else:
            stamp = verdict  # "verified" | "mismatch"
    elif kind == "file":
        try:
            bare_ref, path = _checked_file_ref(ref)
        except ReceiptError as exc:
            raise ReceiptError(f"{name}: {exc}") from exc
        if bare_ref != ref:
            stored_ref = bare_ref  # the studio: tag named this host; store the bare path
        try:
            hazard = classify_file_target(path)
        except BoundedIOError as exc:
            stamp = "attested"
            unverified_reason = f"file could not be stat'd ({exc})"
        else:
            if hazard is not None:
                raise ReceiptError(f"{name}: {hazard}")
            try:
                file_stamps = hash_file_stamps_bounded(path)
            except BoundedIOError as exc:
                stamp = "attested"
                unverified_reason = f"file could not be hashed ({exc})"
            except OSError as exc:
                raise ReceiptError(f"{name}: dangling — file is unreadable ({exc})") from exc
            else:
                stamp = "verified" if file_stamps.sha256 == receipt["sha256"] else "mismatch"
    elif kind == "claim":
        try:
            resolve_claim(ref, chronicle_root)
        except ClaimNotFoundError as exc:
            raise ReceiptError(f"{name}: dangling — {exc}") from exc
        except AmbiguousClaimError as exc:
            raise ReceiptError(f"{name}: ambiguous — {exc}") from exc
        except ProvenanceError as exc:
            raise ReceiptError(f"{name}: malformed claim ref — {exc}") from exc
        stamp = "cites"
    else:  # cmd | url | human
        stamp = "attested"

    stamped = dict(receipt)
    if stored_ref is not None:
        stamped["ref"] = stored_ref
    stamped["checked_at_write"] = stamp
    if unverified_reason is not None:
        stamped["unverified_reason"] = unverified_reason
    # FILE RECEIPTS THAT CAN STILL BE CHECKED (version 2, Task 10). On a
    # verified file receipt only: the length and, inside a git repository, the
    # git blob id of the bytes the receipt vouched for, so a file that later
    # changes can still be told from one that was never what the receipt said
    # (git can find the blob in history; the length tells a grown file from a
    # replaced one). Server stamps, like checked_at_write: neither key is in
    # _RECEIPT_ALLOWED_KEYS, so a caller cannot send one. A mismatch gets
    # neither: the bytes read are not the receipt's.
    if stamp == "verified" and file_stamps is not None:
        stamped["byte_len"] = file_stamps.byte_len
        try:
            in_repo = in_git_repository(path)
        except BoundedIOError:
            stamped["git_blob_unknown"] = (
                f"could not tell within {STAT_TIMEOUT_SECONDS:g}s whether the file "
                "sits in a git repository"
            )
        else:
            if in_repo and file_stamps.git_blob is not None:
                stamped["git_blob"] = file_stamps.git_blob
            elif in_repo:
                stamped["git_blob_unknown"] = "the file changed size while it was read"
    return stamped


def verify_receipts_at_write(receipts: list[dict], chronicle_root: Path) -> list[dict]:
    """
    Verify a verified_by list for record_insight. All-or-nothing: the
    first malformed/dangling/ambiguous receipt rejects the whole call
    (ReceiptError names it, 1-based position included). Returns stamped
    copies; inputs are never mutated.
    """
    if not isinstance(receipts, list):
        raise ReceiptError("verified_by must be a list of receipt dicts")
    return [
        verify_receipt_at_write(receipt, chronicle_root, position=i)
        for i, receipt in enumerate(receipts, start=1)
    ]


def receipt_stamp_counts(receipts: list[dict]) -> dict[str, int]:
    """
    Count checked_at_write stamps for surface rendering ("N verified,
    M attested"). Keys: verified, mismatch, cites, attested. Surfaces
    count ONLY "verified" as verification — mismatch/cites never
    upgrade.
    """
    counts = {"verified": 0, "mismatch": 0, "cites": 0, "attested": 0}
    for receipt in receipts or []:
        stamp = receipt.get("checked_at_write") if isinstance(receipt, dict) else None
        if stamp in counts:
            counts[stamp] += 1
    return counts


# ── Supersedes params (record_insight write semantics) ───────────────────────


def validate_carry_forward(supersedes: list[str] | None, carry_forward_summary: str | None) -> None:
    """
    Enforce the supersedes/carry_forward pairing for record_insight:
    carry_forward_summary is REQUIRED when supersedes is present, and
    <= 500 chars whenever supplied.

    Raises:
        ProvenanceError: on a missing or oversized summary.
    """
    if supersedes and (
        not isinstance(carry_forward_summary, str) or not carry_forward_summary.strip()
    ):
        raise ProvenanceError(
            "carry_forward_summary is required when supersedes is present"
            " — say what the predecessor still teaches"
        )
    if carry_forward_summary is not None and len(carry_forward_summary) > CARRY_FORWARD_MAX_CHARS:
        raise ProvenanceError(
            f"carry_forward_summary exceeds {CARRY_FORWARD_MAX_CHARS} chars"
            f" ({len(carry_forward_summary)})"
        )


# A supersession stated in PROSE: the word, then a claim id AS ITS OBJECT.
#
# TWO GUARDS, both earned by measuring the live corpus rather than by taste
# (3,445 entries, 2026-08-30):
#
# 1. `(?<![0-9a-fA-F])...(?![0-9a-fA-F])` — without it a 64-char window inside a
#    longer hex blob matches, and any base16 dump near the word is refused.
#
# 2. ADJACENCY, not a character window. The first draft allowed 120 characters
#    of anything between the word and the id, and against the real corpus that
#    matched 4 entries of which only ONE was the defect. The other three were
#    entropy-program entries of the shape "supersedes the ~19:31 void run.
#    DRIVER (hash-locked): crn_calib_v2.py sha256 <64-hex>" — the word governs a
#    RUN and the hex is an unrelated artifact digest a hundred characters
#    downstream. A guard with 25% precision on the store it protects is not a
#    guard, it is a tax; it would have refused legitimate registration writes in
#    the entropy lane and taught its author to route around it.
#
#    So the id must be the word's grammatical OBJECT: at most a few connector
#    tokens ("the", "claim", "in", "entry", punctuation) may sit between them.
#    This is exactly the two forms the requirement names — "supersedes <64-hex>"
#    and "supersedes claim <64-hex>" — and nothing looser.
_PROSE_SUPERSEDES_CONNECTORS = r"(?:the|this|that|a|an|in|of|claim|entry|record|id|ids)"
_PROSE_SUPERSEDES_RE = re.compile(
    r"supersed(?:es|ing|ed)\b"
    r"[\s:,;\-–—]*"
    rf"(?:{_PROSE_SUPERSEDES_CONNECTORS}\b[\s:,;\-–—]*){{0,4}}"
    r"(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])",
    re.IGNORECASE,
)


def find_prose_supersession(content: str) -> str | None:
    """The claim id a body claims to supersede in one of TWO NARROW FORMS, or None.

    NOT A DETECTOR FOR "does this body state a supersession". It matches
    ``supersed(es|ing|ed)`` followed, across at most a few whitelisted connector
    tokens, by a bare 64-hex id — i.e. "supersedes <id>" and "supersedes claim
    <id>", and nothing looser. Detection only; never used to fill the field in.
    See validate_no_prose_supersession for why, and for what it cannot see.
    """
    if not content:
        return None
    match = _PROSE_SUPERSEDES_RE.search(content)
    return match.group(1).lower() if match else None


def validate_no_prose_supersession(content: str, supersedes: list[str] | None) -> None:
    """
    Refuse a write whose BODY states a supersession the FIELDS do not perform.

    THE DEFECT THIS CLOSES (two entries in the 2026-08-27 window): an entry
    whose prose reads "supersedes claim <id>" and whose `supersedes` field is
    absent. Nothing is written to the supersession ledger, the predecessor keeps
    surfacing as live, and `inspect_claim` on either id reports an unbroken
    chain — while every human reading the chronicle sees the word and believes
    the chain moved. A governance act that exists only as a sentence.

    WHY REFUSE AND NOT AUTOFILL. Deriving the field from the prose means the
    stack performing a governance act nobody authored, on an id it guessed at,
    writing a ledger record that is then indistinguishable from a deliberate
    one. And `carry_forward_summary` — what the predecessor still teaches —
    cannot be inferred from anything: requiring a human sentence there IS the
    mechanism. So this raises, names the id, and says which two arguments to
    pass. Same posture as validate_carry_forward.

    A present `supersedes` field ends the check: the governance act happened,
    and the prose is then narration of it.

    THIS IS NOT FAIL-CLOSED, AND MUST NOT BE READ AS "THE PROSE AND THE FIELDS
    CANNOT DISAGREE". It is a NARROW, DELIBERATELY UNDER-INCLUSIVE filter on two
    phrasings, and the under-inclusion is the design, not an oversight — the
    first draft allowed 120 chars of anything between the word and the id and
    scored 25% precision against the live corpus, which is a tax rather than a
    guard, and taxes teach authors to route around them. What it therefore does
    NOT catch, measured over 3,445 chronicle entries on 2026-08-30 (220 bodies
    say ``supersed*`` with no ``supersedes`` field; this guard refuses 2):

      * one adjective, or emphasis, defeats the connector whitelist —
        "supersedes prior claim <id>", "supersedes the earlier claim <id>",
        "**supersedes** <id>" are all ACCEPTED;
      * a predecessor named by SHORT id (the 16-hex ``display_id`` form, or a
        12-hex archive id) is not matched at all — the pattern requires exactly
        64 hex, while ``resolve_supersedes`` accepts a unique prefix;
      * a predecessor named in words and no id at all ("SUPERSEDES the earlier
        count in this domain") is invisible by construction.

    And it fires on an explicit DENIAL: "not superseding claim <id>" is refused,
    because the regex reads the word and its object, not the sentence.

    Widening it is a precision decision against the corpus, not a taste call —
    take the measurement before touching the pattern.

    Raises:
        ProvenanceError: naming the id found in the body.
    """
    if supersedes:
        return
    claim_id = find_prose_supersession(content)
    if claim_id is None:
        return
    raise ProvenanceError(
        f"this entry's body states a supersession of claim {claim_id} but the "
        "supersedes FIELD is absent — nothing would be written to the "
        "supersession ledger and the predecessor would keep surfacing as live. "
        f"Pass supersedes=['{claim_id}'] and carry_forward_summary='<what the "
        "predecessor still teaches>'. Refused rather than inferred: the stack "
        "does not perform a supersession its caller did not ask for. If the "
        "body only MENTIONS the id and supersedes nothing, reword it."
    )


def resolve_supersedes(supersedes: list[str], chronicle_root: Path) -> list[tuple[str, dict]]:
    """
    Resolve each supersedes ref (full id or unique prefix) to
    (full_64hex_id, entry). Errors propagate per ref — unknown or
    ambiguous ids reject the whole call. Duplicate refs collapse to one
    predecessor. Order preserved.
    """
    resolved: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for ref in supersedes or []:
        entry, _file, _location = resolve_claim(ref, chronicle_root)
        full_id = derive_claim_id(entry)
        if full_id not in seen:
            seen.add(full_id)
            resolved.append((full_id, entry))
    return resolved


# ── Supersession ledger ──────────────────────────────────────────────────────


def load_supersessions(ledger_path: Path) -> list[dict]:
    """
    Read all ledger records in file order. Missing ledger -> [] (the
    file is created lazily on first append; reading never creates it).
    Corrupt lines are skipped, matching the chronicle read convention.
    """
    return list(_iter_jsonl(Path(ledger_path)))


# Universal-newline line split, the same lines a text-mode open() yields
# (descent._require_ledgers splits the same way), done on BYTES so one line
# that is not UTF-8 is counted on its own instead of failing the whole read.
_LEDGER_LINE_SPLIT = re.compile(rb"\r\n|\r|\n")


class SupersessionLedgerRead:
    """What one read of the supersession ledger found, with its condition.

    records          every object line, in file order, exactly the list
                     load_supersessions returns for a file it can read (so a
                     clean ledger folds byte-for-byte as before);
    present          the ledger path exists;
    unreadable_lines non-blank lines that are not a ledger record the fold can
                     use: not UTF-8, not JSON, not an object, or an object
                     with an unknown action or a non-text superseded_id
                     (fold_supersessions drops those in silence);
    read_error       set when the path exists and could not be read at all
                     (a directory, no permission): every record it holds is
                     unseen, so the line count is unknown.
    """

    __slots__ = ("records", "present", "unreadable_lines", "read_error")

    def __init__(self, records, present, unreadable_lines, read_error):
        self.records = records
        self.present = present
        self.unreadable_lines = unreadable_lines
        self.read_error = read_error

    @property
    def damaged(self) -> bool:
        return self.present and (self.unreadable_lines > 0 or self.read_error is not None)


def read_supersession_ledger(ledger_path: Path) -> SupersessionLedgerRead:
    """
    Read the ledger the way load_supersessions does, and say what was lost.

    load_supersessions skips an unreadable line in silence and returns [] for
    a file it cannot open, so a damaged ledger reads exactly like a clean one
    that retired less. This reader returns the same records and COUNTS what
    it could not use. It never raises for the file's content or access.
    """
    path = Path(ledger_path)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return SupersessionLedgerRead([], False, 0, None)
    except OSError as exc:
        present = os.path.lexists(path)
        return SupersessionLedgerRead(
            [], present, 0, f"{type(exc).__name__}: {exc}" if present else None
        )
    records: list[dict] = []
    unreadable = 0
    for raw in _LEDGER_LINE_SPLIT.split(data):
        try:
            line = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            unreadable += 1
            continue
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError):
            unreadable += 1
            continue
        if not isinstance(obj, dict):
            unreadable += 1
            continue
        records.append(obj)
        if obj.get("action") not in SUPERSESSION_ACTIONS or not isinstance(
            obj.get("superseded_id"), str
        ):
            unreadable += 1
    return SupersessionLedgerRead(records, True, unreadable, None)


def build_supersession_record(
    *,
    action: str,
    superseded_id: str,
    successor_id: str | None = None,
    carry_forward_summary: str | None = None,
    reason: str = "",
    by: str = "",
    vantage: str | None = None,
    predecessor: dict | None = None,
    timestamp: str | None = None,
) -> dict:
    """
    Build one ledger record in the exact spec schema.

    `by` is the recording INSTANCE, not a session_id (attribution-mush
    fix). `predecessor` (the resolved entry) fills the locator hints —
    domain, timestamp, first-120-chars preview — that keep the ledger
    human-legible even if the predecessor file is later lost or
    quarantined.

    Raises:
        SupersessionError: invalid action, non-64-hex ids, missing
            successor/carry_forward on "supersede", or a successor on
            "revoke"/"retire".
    """
    if action not in SUPERSESSION_ACTIONS:
        raise SupersessionError(
            f"invalid supersession action {action!r} (valid: {SUPERSESSION_ACTIONS})"
        )
    if not isinstance(superseded_id, str) or not _FULL_ID_RE.match(superseded_id):
        raise SupersessionError(
            f"superseded_id must be a full 64-hex claim id, got {superseded_id!r}"
        )
    if action == "supersede":
        if not isinstance(successor_id, str) or not _FULL_ID_RE.match(successor_id):
            raise SupersessionError(
                f"supersede requires a full 64-hex successor_id, got {successor_id!r}"
            )
        validate_carry_forward([superseded_id], carry_forward_summary)
    else:
        if successor_id is not None:
            raise SupersessionError(f"{action} records must carry successor_id null")
        validate_carry_forward(None, carry_forward_summary)

    predecessor = predecessor or {}
    return {
        "action": action,
        "timestamp": timestamp or record_stamp(datetime.now(timezone.utc)),  # owner local time
        "superseded_id": superseded_id,
        "successor_id": successor_id,
        "carry_forward_summary": carry_forward_summary,
        "reason": reason,
        "by": by,
        "vantage": vantage,
        "predecessor_domain": _preimage_field(predecessor, "domain"),
        "predecessor_timestamp": _preimage_field(predecessor, "timestamp"),
        "predecessor_preview": _preimage_field(predecessor, "content")[:_PREVIEW_CHARS],
    }


def append_supersession(ledger_path: Path, record: dict) -> dict:
    """
    Append one record to the ledger (parent directory created lazily —
    first write, never import). Validates the action/id core so a
    hand-built record can't poison the fold. Returns the record.
    """
    refuse_if_test_targets_live(ledger_path, store="chronicle/supersessions.jsonl")
    if record.get("action") not in SUPERSESSION_ACTIONS:
        raise SupersessionError(f"invalid supersession action {record.get('action')!r}")
    sid = record.get("superseded_id")
    if not isinstance(sid, str) or not _FULL_ID_RE.match(sid):
        raise SupersessionError(f"superseded_id must be a full 64-hex claim id, got {sid!r}")
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The ledger's write lock is shared with every other process (record_lock);
    # a leaf, so it may sit inside record_insight's shard lock. A ledger smaller
    # than this process last left it is refused, naming the file.
    with (
        chronicle_write_lock(),
        append_only_ledger(path),
        open(path, "a", encoding="utf-8") as f,
    ):
        f.write(json.dumps(record) + "\n")
    return record


def fold_supersessions(records: list[dict]) -> dict[str, dict]:
    """
    Fold the append-only ledger into effective state: a map of
    predecessor claim_id -> its latest effective record (latest action
    per predecessor wins; "revoke" nullifies, restoring surfacing).

    The full record is kept (not a bare successor id) so annotation and
    lineage get carry_forward_summary and locator hints for free; the
    successor map is `record["successor_id"]` (null for "retire").
    """
    fold: dict[str, dict] = {}
    for record in records:
        action = record.get("action")
        sid = record.get("superseded_id")
        if action not in SUPERSESSION_ACTIONS or not isinstance(sid, str):
            continue
        if action == "revoke":
            fold.pop(sid, None)
        else:
            fold[sid] = record
    return fold


def check_supersession_guards(superseded_id: str, successor_id: str, fold: dict[str, dict]) -> None:
    """
    Guards for a new supersede link (both ids already resolved to full
    64-hex):

      - self-supersession refused;
      - double-supersession refused — one successor per predecessor; the
        only coherent amendment is to supersede the successor (a retired
        predecessor MAY still gain a successor: latest action wins);
      - cycles refused — walking the successor chain from the proposed
        successor must never reach the predecessor.

    Raises:
        SupersessionError: naming the colliding claim ids.
    """
    if superseded_id == successor_id:
        raise SupersessionError(
            f"refusing self-supersession: {display_id(superseded_id)} cannot supersede itself"
        )
    existing = fold.get(superseded_id)
    if existing and existing.get("action") == "supersede":
        raise SupersessionError(
            f"claim {display_id(superseded_id)} is already superseded by"
            f" {display_id(existing.get('successor_id') or '')};"
            " supersede the successor to amend"
        )
    visited: set[str] = set()
    cursor: str | None = successor_id
    while cursor:
        if cursor == superseded_id:
            raise SupersessionError(
                f"refusing supersession cycle: {display_id(successor_id)} already"
                f" descends from {display_id(superseded_id)}"
            )
        if cursor in visited:
            break
        visited.add(cursor)
        record = fold.get(cursor)
        cursor = (
            record.get("successor_id") if record and record.get("action") == "supersede" else None
        )


# ── Read-path helpers (partition / annotate) ─────────────────────────────────


def partition_superseded(
    entries: list[dict], fold: dict[str, dict]
) -> tuple[list[dict], list[dict]]:
    """
    Split entries into (live, superseded) by derived claim id. Folded
    "retire" records count as superseded — the read path sees
    retirements (spec's retire_hypothesis reconciliation). Entries are
    returned as-is, order preserved within each partition.
    """
    live: list[dict] = []
    superseded: list[dict] = []
    for entry in entries:
        (superseded if derive_claim_id(entry) in fold else live).append(entry)
    return live, superseded


def annotate_superseded(entries: list[dict], fold: dict[str, dict]) -> list[dict]:
    """
    Annotate-not-drop for the raw query tool: every entry is returned
    (as a copy), superseded ones gain `_superseded_by` (full 64-hex;
    null for retirements) and `_carry_forward_summary` when the ledger
    carries one. Underscore = derived at read, never persisted.
    """
    annotated: list[dict] = []
    for entry in entries:
        record = fold.get(derive_claim_id(entry))
        if record is None:
            annotated.append(entry)
            continue
        copy = dict(entry)
        copy["_superseded_by"] = record.get("successor_id")
        summary = record.get("carry_forward_summary")
        if summary:
            copy["_carry_forward_summary"] = summary
        annotated.append(copy)
    return annotated


def annotate_claim_ids(entries: list[dict]) -> list[dict]:
    """
    with_ids=True support: copies with `claim_id` (full 64-hex) derived
    onto each entry. Never persisted.

    Type- and id-preserving for entries that ALREADY carry a `claim_id`
    (e.g. the protected-source fail-closed sentinel, whose body is withheld
    so its id must NOT be re-derived from the replacement content). Such
    entries are returned UNCHANGED — same object, same class, the true id
    intact. Ordinary entries get a plain-dict copy with the derived id, as
    before.
    """
    annotated = []
    for entry in entries:
        if entry.get("claim_id"):
            # Already carries its true id (and may be a typed dict subclass
            # whose content is withheld) — never copy-flatten or re-derive.
            annotated.append(entry)
            continue
        copy = dict(entry)
        copy["claim_id"] = derive_claim_id(entry)
        annotated.append(copy)
    return annotated


# ── Lineage ──────────────────────────────────────────────────────────────────


def _lineage_row(claim_id: str, role: str, fold: dict[str, dict], chronicle_root: Path) -> dict:
    """
    One lineage record: {claim_id, role, timestamp, domain,
    content_preview, carry_forward_summary?}. Resolves the entry for
    its fields; a dangling predecessor falls back to the ledger's
    locator hints (that is what they are for); a dangling successor
    gets nulls — inspect_claim surfaces the dangle, it doesn't hide it.
    """
    timestamp: str | None = None
    domain: str | None = None
    preview: str | None = None
    try:
        entry, _file, _location = resolve_claim(claim_id, chronicle_root)
        timestamp = _preimage_field(entry, "timestamp")
        domain = _preimage_field(entry, "domain")
        # Protected-source gate (spec §5.4): a lineage row is a 120-char
        # PREVIEW surface — it can never carry the full stakes, so a slice of
        # coupled content would re-decouple. A protected entry withholds its
        # preview to the placeholder (locator fields still surface, so the
        # lineage shape is intact and the row says a protected record is
        # there). Lazy import avoids the protected->provenance cycle.
        from sovereign_stack import protected as _protected

        if _protected.is_protected(entry, _protected.load_protected_fold(chronicle_root)):
            preview = _protected.PROTECTED_PREVIEW_NOTICE
        else:
            preview = _preimage_field(entry, "content")[:_PREVIEW_CHARS]
    except ProvenanceError:
        record = fold.get(claim_id)
        if record:
            timestamp = record.get("predecessor_timestamp") or None
            domain = record.get("predecessor_domain") or None
            preview = record.get("predecessor_preview") or None
    row = {
        "claim_id": claim_id,
        "role": role,
        "timestamp": timestamp,
        "domain": domain,
        "content_preview": preview,
    }
    record = fold.get(claim_id)
    if record and record.get("carry_forward_summary"):
        row["carry_forward_summary"] = record["carry_forward_summary"]
    return row


def walk_lineage(claim_id: str, fold: dict[str, dict], chronicle_root: Path) -> list[dict]:
    """
    Walk the supersession graph both directions from a claim, cycle-safe.

    Backward: every transitive predecessor (N-to-1 consolidation means
    one successor can have many). Forward: the successor chain. Returns
    lineage rows ordered predecessors (by timestamp) -> self ->
    successors (chain order). `claim_id` must be the full 64-hex id
    (resolve prefixes first).
    """
    predecessors_of: dict[str, list[str]] = {}
    for pid, record in fold.items():
        successor = record.get("successor_id")
        if record.get("action") == "supersede" and successor:
            predecessors_of.setdefault(successor, []).append(pid)

    visited: set[str] = {claim_id}
    backward: list[str] = []
    queue = list(predecessors_of.get(claim_id, []))
    while queue:
        pid = queue.pop(0)
        if pid in visited:
            continue
        visited.add(pid)
        backward.append(pid)
        queue.extend(predecessors_of.get(pid, []))

    forward: list[str] = []
    cursor = claim_id
    while True:
        record = fold.get(cursor)
        successor = (
            record.get("successor_id") if record and record.get("action") == "supersede" else None
        )
        if not successor or successor in visited:
            break
        visited.add(successor)
        forward.append(successor)
        cursor = successor

    rows = [_lineage_row(pid, "predecessor", fold, chronicle_root) for pid in backward]
    rows.sort(key=lambda r: stamp_key(r.get("timestamp")))
    rows.append(_lineage_row(claim_id, "self", fold, chronicle_root))
    rows.extend(_lineage_row(sid, "successor", fold, chronicle_root) for sid in forward)
    return rows


# ── Similarity & legacy markers (season_review inputs) ───────────────────────

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def token_overlap(a: str, b: str) -> float:
    """
    Jaccard similarity over lowercase alphanumeric token sets. Both
    empty -> 0.0 (no evidence of overlap is not overlap). Used by
    season_review's supersession / thread-family candidate detection.
    """
    tokens_a = set(_TOKEN_RE.findall((a or "").lower()))
    tokens_b = set(_TOKEN_RE.findall((b or "").lower()))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def has_legacy_marker(entry: dict) -> bool:
    """
    True when the pre-ledger supersession markers (CORRECTED |
    DEFINITIVE | supersedes) appear in the entry's domain OR content —
    the regex scans both fields, a hit in either marks the entry.
    """
    return bool(
        LEGACY_MARKER_RE.search(_preimage_field(entry, "domain"))
        or LEGACY_MARKER_RE.search(_preimage_field(entry, "content"))
    )
