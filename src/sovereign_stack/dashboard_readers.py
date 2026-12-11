"""
Sovereign Console v2 — server-side, token-free data readers.

Every panel added by the v2 reskin is fed from here. The organizing
constraint, and the reason this module exists at all: **the console needs
no bridge credential.** Twelve of the fourteen v2 surfaces are filesystem,
in-package, or no-auth reads; the two that would need the master token
(`GET /api/admin/tokens`, `GET /api/comms/read`) are not read here and
never will be — a KeepAlive daemon holding Anthony's master token is worse
than the design that put it in browser localStorage.

Four disciplines run through every function below.

  1. **FAIL SOFT, NEVER FAIL OPEN.** A missing file, an absent directory,
     malformed JSON, a db that isn't there — all return ``None``. They do
     NOT return ``{"count": 0}``. A plausible zero is indistinguishable
     from a real zero at the panel, and the page has no way to say "this
     source is missing" if the server already answered "it's empty."

     ONE READER DEPARTS FROM THE ``None`` HALF OF THIS, NARROWLY, AND SAYS
     SO: ``read_open_threads_index`` returns an explicit ``{"status":
     "absent", "reason": ..., "last_seen_age_seconds": ...}`` envelope,
     because its panel was specified to render WHY the catalog is
     unusable and HOW OLD the last usable one was, and ``None`` carries
     neither. The prohibition this rule actually enforces is on plausible
     ZEROS, and that envelope contains no count of any kind. See
     ``_index_absent``.

  2. **PROVENANCE IS PART OF THE PAYLOAD.** Every returned dict carries a
     ``source`` (what was read) and an ``age_seconds`` (how old the data
     is). A panel cannot render staleness the server never told it about,
     and three of these sources are dormant instruments: self_model.json
     was last written 2026-05-25, and the retired comms board was 24 days
     silent when this was built.

  3. **EVERYTHING HANGS OFF ``SOVEREIGN_ROOT``.** Resolved fresh on every
     call, never captured at import — the same rule
     ``dashboard.service_log_map()`` follows, so a test's
     ``monkeypatch.setenv("SOVEREIGN_ROOT", tmp_path)`` is honored.

  4. **THE TWO EXTERNAL READERS ARE CACHED AND RESETTABLE.**
     ``fetch_bridge_heartbeat()`` (HTTP) and ``read_guardian()`` (``lsof``
     + ``pgrep``) leave the process. Both cache with a TTL, and both are
     dropped by ``reset_caches()``. That reset is not a convenience: a
     module-level TTL cache plus pytest's arbitrary ordering is precisely
     how a green suite hides a live-system read — a real ``lsof`` result
     cached before a monkeypatch lands would leak into a later test.

Deliberately NOT here: ``metabolize``. It writes to
``metabolism_log.jsonl`` on every ``detect`` call (236 records total, 47
days silent when measured); polling it would add ~3,600/day. Two of the
six metabolism cells it is supposed to feed — "learnings" and "decisions"
— do not exist in its output at all, which is how the prototype's demo
values 23 and 9 survived into its LIVE mode forever. The heartbeat's
``aperture.surfaces`` already carries the same counts, computed, for free.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import dashboard, guardian_tools
from .instants import stamp_key

# ── Tunables (all named, none magic) ────────────────────────────────────────

#: The bridge expires a pending arrival after this long. `_expire_stale`
#: only ever runs on the BRIDGE's own connection, so a naive read of the
#: table shows a long-dead request as live. We apply the cutoff ourselves.
PENDING_WINDOW_SECONDS = 900

#: Past this, the SELF-MODEL MIRROR degrades visually. It still renders its
#: content — a 3-month-old truth is not nothing, it is old.
SELF_MODEL_STALE_DAYS = 14

#: Heartbeat is 9,251 bytes and ~115-154ms, and its `attribution.scan`
#: walks 400 shard files per call. At the page's 3s poll that would be a
#: 400-file walk every 3 seconds forever. 10s floor; 20s in practice.
HEARTBEAT_TTL_SECONDS = 20.0
HEARTBEAT_TIMEOUT_SECONDS = 3.0

#: Guardian shells out to `lsof -iTCP -sTCP:LISTEN` plus two `pgrep`s.
#: Three subprocesses per call is the cost we are caching away.
GUARDIAN_TTL_SECONDS = 45.0
GUARDIAN_TIMEOUT_SECONDS = 5.0

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8100"

_LETTER_BUCKETS = ("to_arrival", "breakthroughs", "to_self")
_SELF_MODEL_CATEGORIES = ("strength", "drift", "blind_spot", "tendency")


# ── Root + small helpers ────────────────────────────────────────────────────


def _sovereign_root() -> Path:
    """Resolved on every call so SOVEREIGN_ROOT overrides are honored."""
    return Path(os.environ.get("SOVEREIGN_ROOT", Path.home() / ".sovereign"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value) -> datetime | None:
    """Parse an ISO-8601 stamp to an AWARE datetime, or None.

    Naive strings are assumed UTC rather than local. The chronicle writes
    both shapes, and the failure direction is a FAIL-OPEN, not a fail-closed:
    on a UTC-4 box, reading a naive stamp as local resolves it 4 hours into
    the FUTURE, so `age` goes negative and a request that is 901s stale
    reads PENDING instead of expired against the 900s window. The arrival
    gate would then show a dead request as live. (An earlier draft of this
    docstring stated the opposite direction — corrected by measurement, see
    test_naive_stamp_is_read_as_utc_not_local.)
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _age_seconds(value) -> float | None:
    dt = _parse_ts(value)
    if dt is None:
        return None
    return max(0.0, (_now() - dt).total_seconds())


def _mtime_age(path: Path) -> float | None:
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return None


def _read_json(path: Path):
    """Parse a JSON file, or None on absent/unreadable/malformed."""
    try:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _is_resolved(value) -> bool:
    """Truthiness is WRONG for this field and the failure would be silent.

    The chronicle's open-thread records are written by several producers
    and the field is not schema-enforced. A string ``"False"`` read by
    ``if rec.get("resolved")`` is True — that reads a box with ~180 open
    threads as 0. The inverse mistake (``not`` on the raw value) reads
    ``"True"`` as unresolved. Only an explicit string-aware comparison
    gets both directions right.

    MEASURED SCOPE, so nobody re-derives it: on this machine's live tree on
    2026-08-30 every record carried a JSON boolean and naive truthiness
    happened to agree. The predicate still earns its place — ``aperture.py``
    uses ``not rec.get("resolved", False)``, which DIVERGES from this one on
    exactly the string case, and this console now renders both counts in
    adjacent panels. Do not delete it on the strength of one clean corpus.
    """
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return bool(value)


# ── Cache plumbing for the two external readers ─────────────────────────────

_CACHE: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()
# One lock PER CACHE KEY, held across the miss path so N concurrent
# snapshots run ONE probe rather than N. See _single_flight.
_probe_locks: dict[str, threading.Lock] = {}

# Set to a truthy value to make both external readers return None without
# probing. The containment for these two seams belongs AT the seam, not in
# one test file's fixture: SOVEREIGN_ROOT redirects neither probe, so any
# other caller of build_snapshot() would otherwise GET the operator's real
# bridge and shell out lsof/pgrep against their real machine.
NO_EXTERNAL_PROBES_ENV = "SOVEREIGN_DASHBOARD_NO_EXTERNAL_PROBES"


class ExternalProbesDisabled(RuntimeError):
    """Raised at the seam when NO_EXTERNAL_PROBES_ENV is set."""


def _refuse_external_probe(what: str) -> None:
    """Fail CLOSED at the exact function that leaves the process.

    Guarding the two READERS instead would be guarding the wrong line: a
    test that stubs `_guardian_probe` or `_http_get_json` with an in-process
    fake is legitimately exercising the real reader, and a reader-level
    guard would silently turn those into `None` assertions. Guarded here,
    a stub REPLACES the guard (correct — nothing leaves the process) while
    an unstubbed caller is refused (also correct).

    Both readers already catch every exception and fail soft to None, so a
    refusal reads as "could not measure", never as a fabricated zero.
    """
    if os.environ.get(NO_EXTERNAL_PROBES_ENV, "").strip():
        raise ExternalProbesDisabled(f"{NO_EXTERNAL_PROBES_ENV} is set; refusing {what}")


def reset_caches() -> None:
    """Drop every cached external probe. Called by tests on BOTH sides of a
    test so cache state can never make test order load-bearing."""
    with _cache_lock:
        _CACHE.clear()


def _single_flight(key: str) -> threading.Lock:
    """The per-key lock for `key`, created once.

    Acquired OUTSIDE `_cache_lock` by the caller: `_cache_lock` guards only
    the dict, and holding it across a 5s subprocess probe would serialize
    every reader in the process, not just the one that missed.
    """
    with _cache_lock:
        lock = _probe_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _probe_locks[key] = lock
        return lock


def _cache_get(key: str, ttl: float):
    """Return `(value,)` on a hit, None on a miss.

    A cached dict gets its `age_seconds` REWRITTEN to the real age of the
    stored value on the way out. Stamping 0.0 at fetch time and then
    re-serving that object for the whole TTL is the "green LIVE badge over
    stale data" shape this module exists to refuse: the GUARDIAN panel read
    "0s old" permanently, because every cache hit re-served the same 0.0.
    The returned dict is a COPY, so the cached object is never mutated and
    successive hits do not accumulate edits.
    """
    with _cache_lock:
        hit = _CACHE.get(key)
    if hit is None:
        return None
    stored_at, value = hit
    age = time.monotonic() - stored_at
    if age > ttl:
        return None
    if isinstance(value, dict) and "age_seconds" in value:
        value = {**value, "age_seconds": round(age, 3)}
    return (value,)  # tuple-wrapped so a cached None is still a hit


def _cache_put(key: str, value) -> None:
    with _cache_lock:
        _CACHE[key] = (time.monotonic(), value)


# ── SPIRAL ──────────────────────────────────────────────────────────────────


def read_spiral_state() -> dict | None:
    """``~/.sovereign/spiral_state.json`` — phase, depth, tool-call count.

    ``tool_call_count`` is what the ACTIVITY panel's synthesized TOOLS lane
    differences against; the raw counter is monotonic, the delta is the
    event. Missing sub-fields stay ``None`` rather than defaulting to 0 —
    "no phase recorded" and "phase 0" are different facts.
    """
    path = _sovereign_root() / "spiral_state.json"
    data = _read_json(path)
    if not isinstance(data, dict):
        return None

    history = data.get("phase_history")
    started = data.get("started")
    return {
        "source": str(path),
        "session_id": data.get("session_id"),
        "current_phase": data.get("current_phase"),
        "reflection_depth": data.get("reflection_depth"),
        "tool_call_count": data.get("tool_call_count"),
        "phase_history_count": len(history) if isinstance(history, list) else None,
        "started": started,
        "session_age_seconds": _age_seconds(started),
        # Age of the FILE — the counter has no self-timestamp, so mtime is
        # the only honest freshness signal for this one.
        "age_seconds": _mtime_age(path),
    }


# ── SELF-MODEL MIRROR ───────────────────────────────────────────────────────


def read_self_model() -> dict | None:
    """``~/.sovereign/self_model.json`` — four categories, newest entry each.

    Age comes from the newest RECORD timestamp, never the file mtime: a
    backup, an rsync, or a dedup pass touches mtime and would report a
    three-month-old self-model as fresh. This panel is one of three fed by
    a dormant instrument, so its age is the most load-bearing field it has.
    """
    path = _sovereign_root() / "self_model.json"
    data = _read_json(path)
    if not isinstance(data, dict):
        return None

    entries: list[dict] = []
    for category in _SELF_MODEL_CATEGORIES:
        raw = data.get(category)
        if not isinstance(raw, list) or not raw:
            continue
        dated = [r for r in raw if isinstance(r, dict)]
        if not dated:
            continue
        newest = max(
            dated,
            key=lambda r: _parse_ts(r.get("timestamp"))
            or datetime.min.replace(tzinfo=timezone.utc),
        )
        entries.append(
            {
                "category": category,
                "observation": newest.get("observation"),
                "timestamp": newest.get("timestamp"),
                "age_seconds": _age_seconds(newest.get("timestamp")),
                "entry_count": len(raw),
            }
        )

    if not entries:
        return None

    ages = [e["age_seconds"] for e in entries if e["age_seconds"] is not None]
    newest_age = min(ages) if ages else None
    entries.sort(key=lambda e: (e["age_seconds"] is None, e["age_seconds"]))

    return {
        "source": str(path),
        "entries": entries,
        "age_seconds": newest_age,
        "stale": bool(newest_age is not None and newest_age > SELF_MODEL_STALE_DAYS * 86400),
        "stale_after_days": SELF_MODEL_STALE_DAYS,
    }


# ── OPEN THREADS ────────────────────────────────────────────────────────────


def read_open_threads(limit: int = 6) -> dict | None:
    """Unresolved threads from ``chronicle/open_threads/**/*.jsonl``.

    RECURSIVE — ``dashboard.py`` reads this tree with ``recursive=True``
    and a flat glob silently misses nested shards. Malformed lines are
    counted, not swallowed: ``malformed_skipped`` is the coverage signal
    that keeps a partial read from reading as a complete one.

    ``unreadable_files`` is the second half of that signal. A file that
    raises on read used to be ``continue``d after ``files_scanned`` had
    already been incremented — so a shard contributing ZERO records read as
    fully scanned, in the one field advertised as proof of coverage. Both
    counters are non-zero-means-partial; neither is decorative.
    """
    directory = _sovereign_root() / "chronicle" / "open_threads"
    if not directory.is_dir():
        return None

    unresolved: list[dict] = []
    malformed = 0
    unreadable = 0
    files = 0
    for path in sorted(directory.rglob("*.jsonl")):
        files += 1
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            unreadable += 1
            continue
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if not isinstance(record, dict):
                malformed += 1
                continue
            if _is_resolved(record.get("resolved")):
                continue
            # A lived thread (lived.is_lived, the one rule) is sent by its
            # time and label only, never its question (owner's ruling,
            # 2026-12-01); dashboard.lived_locator_needed is that rule's call.
            lived_thread = dashboard.lived_locator_needed(record)
            unresolved.append(
                {
                    "thread_id": None if lived_thread else record.get("thread_id"),
                    "domain": record.get("domain") or "",
                    "question": dashboard.LIVED_PREVIEW_NOTICE
                    if lived_thread
                    else (record.get("question") or ""),
                    "timestamp": record.get("timestamp"),
                    "age_seconds": _age_seconds(record.get("timestamp")),
                }
            )

    # Ordered by the stack's one stored-stamp reader (instants.stamp_key), so
    # a zone-less chronicle thread sorts by its New York moment like every
    # other read of the chronicle, not by this module's naive-as-UTC rule,
    # which is for the arrival-gate request store (see _parse_ts).
    unresolved.sort(key=lambda t: stamp_key(t["timestamp"]), reverse=True)
    newest_age = unresolved[0]["age_seconds"] if unresolved else None

    return {
        "source": str(directory),
        "unresolved_count": len(unresolved),
        "threads": unresolved[: max(0, limit)],
        "files_scanned": files,
        "malformed_skipped": malformed,
        "unreadable_files": unreadable,
        "age_seconds": newest_age,
    }


# ── OPEN-THREADS INDEX ──────────────────────────────────────────────────────
#
# The pile the OPEN THREADS panel structurally cannot show. That panel
# renders the 6 NEWEST unresolved threads; on 2026-09-06 there were 191
# open and 176 of them had never been touched. Six of one hundred ninety
# one is not a sample, it is a lid — the newest six are by construction the
# only ones a reader ever sees, so the 138-day-old April rows are invisible
# from the console no matter how long anyone watches it.
#
# This reader does NOT re-derive that catalog. It reads the filing the
# index run writes, and the division of labour is the point: the index
# script walks 163 shard files, classifies, clusters, and assigns owners;
# the dashboard reads ONE json and renders totals. A console that
# recomputed the catalog on a 3-second poll would walk that tree ~28,800
# times a day to answer a question whose answer changes when someone runs
# the index.

#: Where the index run lands its newest output. LATEST.json is the pointer;
#: the dated siblings (``2026-09-06_open-threads-index.json``) are the
#: history and are what `_last_seen` falls back to when the pointer is gone.
OPEN_THREADS_INDEX_DIRNAME = "open-threads-index"
OPEN_THREADS_INDEX_FILENAME = "LATEST.json"

#: Past this the panel degrades visually. The index is a hand-run
#: instrument, not a daemon: a 3-day-old catalog is old, not broken.
OPEN_THREADS_INDEX_STALE_DAYS = 3

#: `similar_to[].reason` opens with this label when the index run grouped a
#: near-duplicate family. See `_duplicate_clusters` for why a free-text
#: prefix is the PRIMARY key here and what happens when it is absent.
_DUP_LABEL_RE = re.compile(r"\bdup-(\d+)")


def _index_absent(path: Path, reason: str, last_seen: Path | None = None) -> dict:
    """The ABSENT envelope: a reason, an age, and NOT ONE COUNT.

    This reader is the module's one deliberate departure from "a missing
    source returns None" (discipline #1 in the module docstring), and the
    departure is narrow: None can carry neither WHY the file is unusable
    nor HOW OLD the last usable one was, and the panel was specified to
    render both. Discipline #1 forbids a PLAUSIBLE ZERO — a shape a panel
    cannot distinguish from a real measurement. There is no count of any
    kind below, so this envelope cannot be misread as one: the panel
    branches on `status` before it reads anything else.

    `last_seen_at` is MTIME-derived and named so. It is a different
    instrument from the `generated_at` a present file carries (that is the
    record's own stamp), and this module already has a test insisting the
    two never get conflated — an rsync moves an mtime, it does not move a
    generation.
    """
    stat_path = last_seen if last_seen is not None else path
    age = _mtime_age(stat_path)
    seen_at = None
    if age is not None:
        with contextlib.suppress(OSError, OverflowError, ValueError):
            seen_at = datetime.fromtimestamp(stat_path.stat().st_mtime, tz=timezone.utc).isoformat()
    return {
        "source": str(path),
        "status": "absent",
        "reason": reason,
        "last_seen_source": str(stat_path) if age is not None else None,
        "last_seen_at": seen_at,
        "last_seen_age_seconds": age,
        "age_seconds": None,
    }


def _newest_index_sibling(directory: Path, exclude: Path) -> Path | None:
    """Newest dated index file, for "the age of whatever last existed".

    A vanished LATEST.json does not mean the catalog never existed; the
    dated files are still there and their mtime is the honest answer to
    "how long since anyone ran this." Returns None when the directory
    itself is gone, which is the case where the true answer is "never".
    """
    try:
        candidates = [
            p for p in directory.glob("*.json") if p.is_file() and p.resolve() != exclude.resolve()
        ]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _duplicate_clusters(open_entries: list[dict]) -> tuple[int, int, str]:
    """(clusters, members, method) over the near-duplicate families.

    TWO ALGORITHMS, and which one ran is part of the payload, because a
    number nobody can tie to the filing beside it is a rumour.

    PRIMARY — group by the ``dup-NN`` label the index run writes into each
    ``similar_to[].reason``, and count only families with **two or more
    OPEN members**. Verified against the 2026-09-06 filing: 14 clusters
    covering 40 open ids, exactly what its section (a) reports. Both halves
    of the rule are load-bearing — 15 labels appear, and `dup-05` is
    dropped because three of its four members are already resolved, so a
    "cluster" of one open thread is not a duplicate of anything.

    FALLBACK — connected components over ``similar_to[].thread_id``,
    restricted to open entries. Structural, using only schema fields, and
    it exists so that a future index run which stops writing the free-text
    label degrades to a defensible number instead of to ZERO. Zero clusters
    while `similar_to` links plainly exist is the fabricated-zero this
    house forbids, and a regex over prose is exactly the kind of coupling
    that breaks quietly. Named in the payload as `similar-to-components`
    because it does NOT reproduce the filing's number (16/47 vs 14/40 on
    the 09-06 data): the label groups a semicolon-split family that the
    link graph splits in two, and it ignores links carrying no label.
    """
    labelled: dict[str, set[str]] = {}
    adjacency: dict[str, set[str]] = {}
    open_ids = {e.get("thread_id") for e in open_entries if e.get("thread_id")}

    for entry in open_entries:
        this_id = entry.get("thread_id")
        similar = entry.get("similar_to")
        if not this_id or not isinstance(similar, list):
            continue
        for link in similar:
            if not isinstance(link, dict):
                continue
            match = _DUP_LABEL_RE.search(str(link.get("reason") or ""))
            if match:
                labelled.setdefault(f"dup-{match.group(1)}", set()).add(this_id)
            other = link.get("thread_id")
            if isinstance(other, str) and other in open_ids and other != this_id:
                adjacency.setdefault(this_id, set()).add(other)
                adjacency.setdefault(other, set()).add(this_id)

    # GATED ON `labelled`, NOT ON `families`, and the difference is a real
    # fault. If a catalog carries dup-NN labels but every family has aged
    # down to a single open member, `families` is empty while the label
    # convention is very much alive — gating on it would fall through to
    # components and report a number under a method name that is not the
    # one in force. Zero clusters by dup-label is the honest answer there,
    # and `dup-05` in the 2026-09-06 filing is exactly that shape already.
    if labelled:
        families = [ids for ids in labelled.values() if len(ids) >= 2]
        return len(families), sum(len(ids) for ids in families), "dup-label"

    seen: set[str] = set()
    components = 0
    members = 0
    for start in sorted(adjacency):
        if start in seen:
            continue
        stack = [start]
        component: set[str] = set()
        while stack:
            node = stack.pop()
            if node in component:
                continue
            component.add(node)
            seen.add(node)
            stack.extend(adjacency.get(node, set()) - component)
        if len(component) >= 2:
            components += 1
            members += len(component)
    return components, members, "similar-to-components"


def _tally(pairs, *, chronological: bool = False) -> list[dict]:
    """Counted breakdown as an ORDERED list, not a dict.

    A list because the order is a decision the server makes and JSON object
    key order is not a contract the page should have to trust. Categories
    and gate-shapes sort biggest-first (ties by name, so the panel does not
    reshuffle between polls on equal counts); months sort chronologically,
    because "2026-04" before "2026-05" is information and "72 before 52" is
    not — a month axis that jumps around by size is unreadable as a trend.
    """
    counts: dict[str, int] = {}
    for value in pairs:
        counts[value] = counts.get(value, 0) + 1
    if chronological:
        ordered = sorted(counts.items())
    else:
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"name": name, "count": count} for name, count in ordered]


def read_open_threads_index() -> dict:
    """``~/.sovereign/filings/open-threads-index/LATEST.json`` — the catalog.

    ALWAYS returns a dict, never None: see `_index_absent` for why this one
    reader carries an explicit absent envelope instead.

    THE DENOMINATOR IS DERIVED, NOT COPIED, AND IT IS ONE NUMBER. The
    filing's `coverage.counts` carries no by-category, by-month, by-shape,
    answered-elsewhere or cluster totals, so every breakdown here is
    computed from `entries` with `status == "open"`. That gives 191 on the
    09-06 file, which equals `coverage.counts.open_including_nested`, and
    the reader cross-checks exactly that: `counts_reconcile` is False when
    the derivation and the file's own coverage line disagree, which is a
    coverage signal, not a crash.

    Be careful reading this against the filing's prose. THE .MD MIXES TWO
    DENOMINATORS: its by-category and by-gate-shape tables sum to 191 (all
    open), while its by-month table and its "176 never touched" are scoped
    to the 190 TOP-LEVEL rows and silently drop the one nested entry from
    `tech-debt,compaction,auto-detection/log.jsonl`. Nothing in an entry
    marks it nested, so the 190 view is not reconstructible from the JSON.
    This panel uses ONE denominator for everything and states it, so its
    April count reads 17 where the filing's table reads 16, and its
    never-touched reads 177 where the filing reads 176. Both are right
    about different sets; only one of them can be a panel.

    MALFORMED IS A THREE-PART BAR, and it is deliberately not stricter: a
    dict, an `entries` list, and a parseable generation stamp. The stamp is
    looked for at `coverage.generated_at_utc`, then top-level
    `generated_at_utc`, then top-level `generated_at` — a fallback chain
    rather than one key, because the LATEST.json writer is a separate
    program from the one that produced the file this was verified against,
    and a cosmetic difference in where it puts its own timestamp must not
    render the panel ABSENT. An `entries` list that is EMPTY is a real
    zero and renders present: a catalog honestly reporting nothing open is
    a measurement, and refusing to show it would be the mirror-image lie.
    """
    directory = _sovereign_root() / "filings" / OPEN_THREADS_INDEX_DIRNAME
    path = directory / OPEN_THREADS_INDEX_FILENAME

    if not path.is_file():
        # Two different absences, and telling them apart is the whole
        # value of the line: a missing pointer beside dated files means an
        # index run happened and did not update LATEST.json, which is a
        # different problem from an index that has never been run here.
        sibling = _newest_index_sibling(directory, path)
        reason = (
            "LATEST.json not found — dated index files exist, so the pointer is missing"
            if sibling is not None
            else "LATEST.json not found — no index run has landed here"
        )
        return _index_absent(path, reason, last_seen=sibling)

    payload = _read_json(path)
    if payload is None:
        return _index_absent(path, "LATEST.json is unreadable or not valid JSON")
    if not isinstance(payload, dict):
        return _index_absent(path, "LATEST.json is not a JSON object")

    entries = payload.get("entries")
    if not isinstance(entries, list):
        return _index_absent(path, "LATEST.json carries no `entries` list")

    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    generated_at = None
    for candidate in (
        coverage.get("generated_at_utc"),
        payload.get("generated_at_utc"),
        payload.get("generated_at"),
    ):
        if _parse_ts(candidate) is not None:
            generated_at = candidate
            break
    if generated_at is None:
        return _index_absent(path, "LATEST.json carries no parseable generation timestamp")

    open_entries = [
        e for e in entries if isinstance(e, dict) and str(e.get("status") or "") == "open"
    ]

    def _untouched(entry: dict) -> bool:
        touches = entry.get("touches")
        if isinstance(touches, dict):
            return not touches.get("count")
        return not touches

    never_touched = sum(1 for e in open_entries if _untouched(e))
    answered = sum(1 for e in open_entries if e.get("answered_elsewhere") not in (None, "", [], {}))
    clusters, cluster_members, cluster_method = _duplicate_clusters(open_entries)

    counts = coverage.get("counts") if isinstance(coverage.get("counts"), dict) else {}
    declared = counts.get("open_including_nested")
    reconcile = None if not isinstance(declared, int) else declared == len(open_entries)

    return {
        "source": str(path),
        "status": "present",
        "author": payload.get("author") if isinstance(payload.get("author"), str) else None,
        "generated_at": generated_at,
        # The record's own stamp, NOT the file's mtime. `last_seen_age_seconds`
        # on the absent envelope is the mtime one; they are never the same field.
        "age_seconds": _age_seconds(generated_at),
        "stale_after_days": OPEN_THREADS_INDEX_STALE_DAYS,
        "entries_total": len(entries),
        "open_count": len(open_entries),
        "never_touched": never_touched,
        "touched": len(open_entries) - never_touched,
        "answered_elsewhere": answered,
        "duplicate_clusters": clusters,
        "duplicate_cluster_members": cluster_members,
        "cluster_method": cluster_method,
        "by_category": _tally(str(e.get("category") or "(uncategorized)") for e in open_entries),
        "by_month": _tally(
            ((str(e.get("opened") or "")[:7] or "(undated)") for e in open_entries),
            chronological=True,
        ),
        "by_shape": _tally(str(e.get("shape") or "none") for e in open_entries),
        "declared_open_including_nested": declared if isinstance(declared, int) else None,
        "counts_reconcile": reconcile,
    }


# ── ARRIVAL GATE ────────────────────────────────────────────────────────────


def read_arrival_gate() -> dict | None:
    """Pending arrivals from the bridge's ``session_tokens.db``, READ-ONLY.

    Three things this deliberately does:

    * Opens with a ``mode=ro`` URI so a missing db raises rather than being
      CREATED. A dashboard that brings the bridge's token store into
      existence is a write nobody authorized.
    * Does NOT use ``immutable=1``. The bridge writes this file live;
      immutable reads can return torn pages.
    * Applies ``PENDING_WINDOW_SECONDS`` itself (see the constant).

    The TOKENS half of the design's "ARRIVAL GATE · TOKENS" card is
    omitted, not silently emptied. ``GET /api/admin/tokens`` is master-token
    only; the README's "degrade silently on 401/403" renders an empty list,
    which reads as "no session tokens exist" — a false statement produced
    by a permissions failure. We state the unavailability instead.
    """
    path = _sovereign_root() / "bridge" / "session_tokens.db"
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT rid, code, source_instance, seat_description, requested_scope, "
            "status, created_at FROM arrival_requests"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()

    now = _now()
    pending: list[dict] = []
    expired_by_cutoff = 0
    for row in rows:
        if (row["status"] or "").strip().lower() != "pending":
            continue
        created = _parse_ts(row["created_at"])
        age = (now - created).total_seconds() if created else None
        if age is not None and age > PENDING_WINDOW_SECONDS:
            expired_by_cutoff += 1
            continue
        pending.append(
            {
                # `rid` is DELIBERATELY ABSENT. It is a 192-bit capability
                # token (`arq_` + secrets.token_urlsafe(24)) and it is the
                # SOLE input GET /api/arrival/poll/{rid} requires — that
                # route takes no bearer, no CSRF, no signature, and the
                # first caller to poll an approved rid consumes the one
                # session-token mint. /snapshot.json is served
                # unauthenticated with Access-Control-Allow-Origin: *, so
                # publishing the rid there hands any origin (or any local
                # process) both token theft and, by polling faster than the
                # gate's discipline threshold, denial of arrival. Nothing
                # on the page ever read it. Do not re-add it, under this
                # name or another. See test_rid_never_reaches_the_snapshot.
                "code": row["code"],
                "source_instance": row["source_instance"],
                "seat_description": row["seat_description"],
                "requested_scope": row["requested_scope"],
                "created_at": row["created_at"],
                "age_seconds": age,
            }
        )

    pending.sort(key=lambda p: (p["age_seconds"] is None, p["age_seconds"]))

    return {
        "source": str(path),
        "status": "asked" if pending else "quiet",
        "pending": pending,
        "pending_count": len(pending),
        "expired_by_cutoff": expired_by_cutoff,
        "pending_window_seconds": PENDING_WINDOW_SECONDS,
        "total_requests": len(rows),
        # Explicit unavailability — never an empty list. See the docstring.
        "tokens_available": False,
        "tokens_note": "session-token list not available without the master token",
        "age_seconds": _mtime_age(path),
    }


# ── LINEAGE LETTERS (replaces the retired COMMS board) ──────────────────────


_FRONTMATTER_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")
_FILENAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})[-_]?(.*)$")
# A frontmatter block is a handful of lines. Past this, the file is
# malformed and scanning further is walking the body. See _letter_frontmatter.
_MAX_FRONTMATTER_LINES = 50


def _letter_frontmatter(path: Path) -> dict:
    """Read ONLY the YAML frontmatter block — never a byte of the body.

    The body of a lineage letter is a private thing written by one instance
    to another; it does not belong on an ops dashboard. Enforced
    structurally by REQUIRING the closing ``---`` — not merely by stopping
    at it. An earlier version read "until the next ``---`` or EOF", which
    meant a letter with an opening delimiter and no closing one had its
    entire body scanned with the frontmatter regex; a body line reading
    ``from: <something private>`` was published onto an unauthenticated
    route. A malformed letter now degrades to no metadata instead.

    Two bounds, both load-bearing:

    * ``_MAX_FRONTMATTER_LINES`` caps the scan. A frontmatter block is a
      handful of lines; anything longer is malformed, and without a cap a
      single unterminated 20MB letter walks in full on every 3s poll of
      every open tab (measured: 0.4ms -> 73.2ms, and this reader has no
      TTL cache to absorb it).
    * Fields are only returned once the terminator is seen. Partial
      results from a truncated scan are discarded.
    """
    fields: dict[str, str] = {}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            first = handle.readline().strip()
            if first != "---":
                return {}
            terminated = False
            for index, line in enumerate(handle):
                if index >= _MAX_FRONTMATTER_LINES:
                    break
                if line.strip() == "---":
                    terminated = True
                    break
                match = _FRONTMATTER_KEY.match(line.rstrip("\n"))
                if match:
                    fields[match.group(1)] = match.group(2).strip()
    except OSError:
        return {}
    return fields if terminated else {}


def read_lineage_letters(limit: int = 6) -> dict | None:
    """Newest lineage letters by mtime — TITLE AND DATE ONLY.

    Replaces the design's COMMS panel. The comms board was RETIRED in
    2026-06; its newest message was 24 days old when this was built and the
    freshest traffic on it was automated hq-pulse alerts, not
    correspondence. Wiring a dead transport to a live-looking panel is the
    exact "green LIVE badge over stale data" failure the v2 prototype ships.
    Lineage letters are where correspondence actually moved.
    """
    base = _sovereign_root() / "comms" / "letters"
    if not base.is_dir():
        return None

    letters: list[dict] = []
    counts: dict[str, int] = {}
    for bucket in _LETTER_BUCKETS:
        directory = base / bucket
        if not directory.is_dir():
            counts[bucket] = 0
            continue
        paths = [p for p in directory.glob("*.md") if p.is_file()]
        counts[bucket] = len(paths)
        for path in paths:
            meta = _letter_frontmatter(path)
            stem_match = _FILENAME_DATE.match(path.stem)
            date = meta.get("written_at") or meta.get("event_date")
            if not date and stem_match:
                date = stem_match.group(1)
            title = meta.get("title")
            if not title:
                slug = stem_match.group(2) if stem_match else path.stem
                title = slug.replace("-", " ").replace("_", " ").strip().title() or path.stem
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            letters.append(
                {
                    "bucket": bucket,
                    "title": title,
                    "date": date,
                    "from": meta.get("from") or meta.get("written_by"),
                    "age_seconds": _age_seconds(date),
                    "_mtime": mtime,
                }
            )

    if not counts:
        return None

    letters.sort(key=lambda letter: letter["_mtime"], reverse=True)
    for letter in letters:
        letter.pop("_mtime", None)

    ages = [letter["age_seconds"] for letter in letters if letter["age_seconds"] is not None]
    return {
        "source": str(base),
        "letters": letters[: max(0, limit)],
        "counts": counts,
        "total": sum(counts.values()),
        "age_seconds": min(ages) if ages else None,
    }


# ── GUARDIAN ────────────────────────────────────────────────────────────────


# System binaries the guardian probe shells out to. Resolved by ABSOLUTE PATH,
# never by bare name: `lsof` lives in /usr/sbin, which launchd's plist PATH for
# this daemon does not contain (venv/bin:/opt/homebrew/bin:/usr/local/bin:
# /usr/bin:/bin). A bare ["lsof", ...] therefore raises FileNotFoundError inside
# the daemon while working perfectly from an interactive shell whose PATH has
# /usr/sbin -- the panel went dark for exactly this reason on 2026-08-30 and the
# fail-soft None hid the cause. Same class as the /usr/bin/log-vs-zsh-builtin
# trap this house already carries: for a system tool, resolve the path, do not
# inherit it.
_PROBE_SEARCH_DIRS = ("/usr/sbin", "/usr/bin", "/bin", "/sbin", "/opt/homebrew/bin")


def _resolve_tool(name: str) -> str:
    """Absolute path for a system binary, PATH first then known sbin dirs.

    Returns the bare name if nothing resolves, so the caller still raises the
    same FileNotFoundError it always did rather than silently doing nothing.
    """
    found = shutil.which(name)
    if found:
        return found
    for d in _PROBE_SEARCH_DIRS:
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return name


def _guardian_probe() -> tuple[list[str], dict[str, bool], int]:
    """Collect guardian's inputs synchronously.

    Deliberately NOT ``asyncio.run(guardian_tools._status_async())``: this
    runs inside a ThreadingHTTPServer worker thread, and spinning a fresh
    event loop per snapshot to drive three subprocesses is more machinery
    for the same three subprocesses. The SCORING is still
    ``guardian_tools._evaluate_status`` — the pure function is the part
    worth sharing, and re-implementing it here would let the dashboard's
    idea of "healthy" drift from the guardian's.
    """
    _refuse_external_probe("lsof/pgrep guardian probe")
    # "+c 0" asks lsof for the FULL command name. Its default cuts the name to
    # 9 characters ("ExampleVPN" for a process named ExampleVPNExtension), which made the
    # warning unreadable. Expected-list matching is by exact name; every name
    # on the list today is 9 characters or fewer, so full names still match.
    listener = subprocess.run(
        [_resolve_tool("lsof"), "-iTCP", "-sTCP:LISTEN", "-n", "-P", "+c", "0"],
        capture_output=True,
        text=True,
        timeout=GUARDIAN_TIMEOUT_SECONDS,
        check=False,
    )
    services: dict[str, bool] = {}
    # Names and match commands come from ONE place, guardian_tools.SERVICE_PROBES,
    # shared with guardian_tools._status_async (lane 2026-11-14, fix 2). The
    # `guardian_status` tool that used to call _status_async is retired
    # (server.RETIRED_TOOLS, refused before dispatch), so this console probe is
    # the live caller. This used to be its own copy of `pgrep -x sovereign`,
    # which matched nothing: the Stack runs under Python.
    for name, args in guardian_tools.SERVICE_PROBES:
        found = subprocess.run(
            [_resolve_tool("pgrep"), *args],
            capture_output=True,
            text=True,
            timeout=GUARDIAN_TIMEOUT_SECONDS,
            check=False,
        )
        services[name] = bool(found.stdout.strip())
    # A failed lsof (any exit code, nothing on stdout) needs no special case
    # here: it is handed on as an empty read, and the scorer's zero-listeners
    # branch (guardian_tools._evaluate_status) is what makes it NOT MEASURED
    # (health None, one stable issue) rather than a clean box (HQ review F1).
    # The exit code alone cannot tell "failed" from "no match": lsof exits 1
    # for both.
    #
    # THE EXIT CODE IS STILL PUBLISHED (guardian lifecycle spec v2, F1). A
    # non-zero exit WITH partial output reaches the scorer looking exactly
    # like a complete read, and the signal ledger now closes a guardian
    # signal on absence. So the reader hands the code on, and the ledger
    # counts a probe as measured only with code 0 AND the positive control
    # (the caller's own listener) seen. The scorer itself is unchanged.
    return (listener.stdout or "").splitlines(), services, listener.returncode


def read_guardian() -> dict | None:
    """Security posture via ``guardian_tools._evaluate_status``. Cached.

    Fails soft to ``None`` on any probe failure — a guardian panel that
    invents a 100 because ``lsof`` is missing is worse than one that says
    it could not measure.
    """
    hit = _cache_get("guardian", GUARDIAN_TTL_SECONDS)
    if hit is not None:
        return hit[0]

    lock = _single_flight("guardian")
    with lock:
        # Re-check under the lock: the thread that held it may have just
        # filled the cache, and the point of the lock is that its waiters
        # do NOT then each run their own three subprocesses.
        hit = _cache_get("guardian", GUARDIAN_TTL_SECONDS)
        if hit is not None:
            return hit[0]
        return _read_guardian_uncached()


def _read_guardian_uncached() -> dict | None:
    try:
        probed = _guardian_probe()
        # A 2-tuple (older stubs) carries no return code, which the signal
        # ledger reads as an unmeasured probe: it fails toward not closing.
        if len(probed) == 3:
            listener_lines, services, returncode = probed
        else:
            listener_lines, services = probed
            returncode = None
        # The expected list is read here, not inside the pure scorer: a read of
        # <guardian root>/expected_listeners.json that never creates anything.
        status = guardian_tools._evaluate_status(
            listener_lines, services, guardian_tools.load_expected_listeners()
        )
        # THE POSITIVE CONTROL (spec v2, 3.1a): the read reached at least this
        # process's own listening socket. A process with no listener (the stdio
        # server) never sees it, and its probes are then unmeasured.
        records, _ = guardian_tools.parse_listeners(listener_lines)
        own_pid = os.getpid()
        control_seen = any(r.get("pid") == own_pid for r in records)
    except Exception:
        _cache_put("guardian", None)
        return None

    issues = status.get("issues") or []
    # guardian_tools returns the literal ["No issues detected"] for a clean
    # box — that is prose, not a finding, and rendering it as a red issue
    # row would be a false alarm on a healthy machine.
    real_issues = [i for i in issues if i != "No issues detected"]
    result = {
        "source": "guardian_tools._evaluate_status",
        "health_score": status.get("health_score"),
        # Distinct listening sockets (not lsof lines), since 2026-11-14.
        "listeners": status.get("listeners"),
        "distinct_ports": status.get("distinct_ports"),
        "bind_scopes": status.get("bind_scopes"),
        "unparsed_lines": status.get("unparsed_lines"),
        "expected_listeners": status.get("expected_listeners"),
        "ollama_localhost_only": status.get("ollama_localhost_only"),
        "issues": real_issues,
        "issue_count": len(real_issues),
        "services": status.get("services"),
        "timestamp": status.get("timestamp"),
        "age_seconds": 0.0,
        "cache_ttl_seconds": GUARDIAN_TTL_SECONDS,
        # Read by the signal ledger only; the console panel ignores both.
        "listener_returncode": returncode if isinstance(returncode, int) else None,
        "listener_control_seen": control_seen,
    }
    _cache_put("guardian", result)
    return result


# ── BRIDGE HEARTBEAT ────────────────────────────────────────────────────────


def _http_get_json(url: str, timeout: float):
    _refuse_external_probe(f"HTTP GET {url}")
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def fetch_bridge_heartbeat() -> dict | None:
    """``GET /api/heartbeat`` on the local bridge — NO AUTHENTICATION.

    That is the point: the heartbeat is the one bridge door that needs no
    credential, and it already carries everything v2 wanted the master
    token for. ``aperture.surfaces`` replaces ``metabolize`` outright —
    insight/thread/handoff counts, precomputed, no write, no chronicle
    walk on our side.

    Two field traps, both live-verified: the key is ``tools``, not
    ``tool_count`` (the prototype's fallback is backwards), and ``version``
    is resolved once at bridge import so it goes stale —
    ``source_commit``/``bridge_commit`` are the fields that cannot.
    """
    hit = _cache_get("heartbeat", HEARTBEAT_TTL_SECONDS)
    if hit is not None:
        return hit[0]

    lock = _single_flight("heartbeat")
    with lock:
        hit = _cache_get("heartbeat", HEARTBEAT_TTL_SECONDS)
        if hit is not None:
            return hit[0]
        return _fetch_bridge_heartbeat_uncached()


def _fetch_bridge_heartbeat_uncached() -> dict | None:
    base = os.environ.get("SOVEREIGN_BRIDGE_URL", DEFAULT_BRIDGE_URL).rstrip("/")
    try:
        payload = _http_get_json(f"{base}/api/heartbeat", HEARTBEAT_TIMEOUT_SECONDS)
    except Exception:
        _cache_put("heartbeat", None)
        return None

    if not isinstance(payload, dict):
        _cache_put("heartbeat", None)
        return None

    aperture = payload.get("aperture") if isinstance(payload.get("aperture"), dict) else {}
    gate = payload.get("gate") if isinstance(payload.get("gate"), dict) else {}
    service_start = payload.get("service_start_time")

    result = {
        "source": f"{base}/api/heartbeat",
        "version": payload.get("version"),
        # `tools`, not `tool_count` — the latter does not exist.
        "tools": payload.get("tools"),
        "source_commit": payload.get("source_commit"),
        "bridge_commit": payload.get("bridge_commit"),
        "service_start_time": service_start,
        "service_uptime_seconds": _age_seconds(service_start),
        # Design A4: true / false / null as the bridge said it. The flag is
        # copied verbatim: null is "the bridge could not decide", never false,
        # and both keys are None when the bridge predates the field. The REASON
        # is not copied since 2026-12-02 (version 2 console, review DA11 a): it
        # can carry git's error text and a folder path, so it is said in the
        # console's own fixed words (plain_predates_reason), or "reason not
        # shown". Key name, shape and position unchanged.
        "served_predates_head": payload.get("served_predates_head"),
        "served_predates_head_reason": plain_predates_reason(
            payload.get("served_predates_head"), payload.get("served_predates_head_reason")
        ),
        "aperture_surfaces": aperture.get("surfaces"),
        "gate_total_pending_all_substrates": gate.get("total_pending_all_substrates"),
        "gate_total_pending_claim_bearing": gate.get("total_pending_claim_bearing"),
        "arrival_gate": payload.get("arrival_gate"),
        "age_seconds": 0.0,
        "cache_ttl_seconds": HEARTBEAT_TTL_SECONDS,
    }
    _cache_put("heartbeat", result)
    return result


# ── COMMS line (cockpit integration, 2026-10-10) ────────────────────────────

#: The launchd spool daemon polls chat.db every few seconds and rewrites its
#: status file each poll; the HQ module audit's json_key probe uses the same
#: 60 s freshness bound.
COMMS_SPOOL_STALE_SECONDS = 60.0

#: How far back from the end of inbound.jsonl to look for the newest inbound
#: row. Records are a few hundred bytes; this is thousands of them.
COMMS_TAIL_BYTES = 256 * 1024


def _newest_inbound(path: Path) -> dict | None:
    """The newest is_from_me == 0 record in the spool's tail, or None. Reads a
    bounded tail; a torn first line from the seek is skipped as malformed."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - COMMS_TAIL_BYTES))
            tail = f.read()
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(rec, dict) and rec.get("is_from_me") == 0:
            return rec
    return None


def read_comms() -> dict | None:
    """The HQ panel's comms line, from the launchd iMessage spool ONLY.

    Sources: ``$SOVEREIGN_ROOT/imessage/daemon_status.json`` and
    ``inbound.jsonl``, both read-only. chat.db is deliberately not read here.

    WHAT THIS CANNOT KNOW, AND SO NEVER CLAIMS: whether a text was answered.
    The spool holds inbound rows only, so ``unanswered_for_s`` is always
    ``None`` (unknown) and the page renders no answered/unanswered claim.

    WHAT NEVER LEAVES THE DISK: the message body, the handle, the chat guid.
    /snapshot.json carries a CORS wildcard; this section holds a rowid,
    timestamps and the spool's health, nothing else.

    ``None`` when the status file is absent, unreadable or malformed (the
    panel renders "comms unavailable", never a zero). Served ONLY through
    the Studio-only GET /hq/status, never /snapshot.json (CORS wildcard).
    """
    spool = _sovereign_root() / "imessage"
    status_path = spool / "daemon_status.json"
    status = _read_json(status_path)
    if not isinstance(status, dict):
        return None

    last_poll = status.get("last_poll")
    if isinstance(last_poll, (int, float)) and not isinstance(last_poll, bool):
        raw_age = time.time() - float(last_poll)
    else:
        raw_age = _mtime_age(status_path)
    ok = status.get("ok") is True
    # A last_poll in the future (a clock jump, a bad write) is not "fresh":
    # it reads stale, and the age is reported as unknown.
    future = raw_age is not None and raw_age < 0
    spool_age = None if future else raw_age
    stale = spool_age is None or spool_age > COMMS_SPOOL_STALE_SECONDS

    inbound = spool / "inbound.jsonl"
    # A missing or unreadable spool file is its own state, never "no texts".
    inbound_readable = inbound.is_file() and os.access(inbound, os.R_OK)
    rec = _newest_inbound(inbound) if inbound_readable else None
    last_at = last_age = last_rowid = None
    if rec is not None:
        eastern = rec.get("date_iso_eastern")
        last_at = eastern if isinstance(eastern, str) else None
        # Age from the UTC stamp: _parse_ts reads a naive stamp as UTC, so
        # handing it the Eastern one would be four hours off.
        last_age = _age_seconds(rec.get("date_utc"))
        rowid = rec.get("rowid")
        last_rowid = rowid if isinstance(rowid, int) and not isinstance(rowid, bool) else None

    return {
        "source": str(spool),
        "spool_ok": ok,
        "spool_error": status.get("error") is not None,
        "spool_age_s": round(spool_age, 1) if spool_age is not None else None,
        "spool_stale": stale,
        "inbound_readable": inbound_readable,
        "last_inbound_at": last_at,
        "last_inbound_age_s": round(last_age) if last_age is not None else None,
        "last_inbound_rowid": last_rowid,
        "unanswered_for_s": None,
        "age_seconds": round(spool_age, 1) if spool_age is not None else None,
    }


# ── WHAT IS RUNNING (version 2 console, 2026-12-02, piece D1) ───────────────
#
# On 2026-12-01 the owner restarted nothing and could not tell from the page
# which code each process was running. Three commits answer it, and they come
# from three different moments:
#
#   * the CONSOLE's own: read ONCE, when this process imported its code
#     (capture_loaded, called at dashboard_web import), never at request time,
#     so a console left running after the disk moved keeps saying what it
#     loaded and the difference shows;
#   * the STACK's: the bridge heartbeat's source_commit and service_start_time,
#     which the bridge itself reads once at its start (bridge.py
#     _compute_runtime_receipt). The bridge publishes them from `rev-parse
#     --short`, whose length git chooses, so commits are compared by PREFIX,
#     never by string equality;
#   * the DISK's: HEAD of the repository this module runs from, re-read
#     through the cache below.
#
# Three answers, never two: a commit that cannot be read makes the whole
# comparison "cannot tell" (agree None), never "agree" and never "differ".
# The bridge's own served_predates_head is shown as the bridge gave it, beside
# the comparison, so this page never re-derives an answer that could
# contradict the bridge's on the same screen.
#
# Not covered, and said so in the payload: the Stack's MCP server on port 3434
# (sovereign-sse) publishes no commit and no start time, so what IT loaded
# has no source here.

#: How long one reading of the disk's HEAD is reused.
#:   Who set it: the version 2 console build (D1), 2026-12-02.
#:   Why: the page polls every 3 s; two git subprocesses per poll per open tab
#:     buys nothing, since a commit or checkout is seen within this window.
#:   Measured from: nothing measured; the bridge's own HEAD probe re-reads on
#:     a similar order (bridge.py HEAD_PROBE_INTERVAL).
#:   When reached: the next snapshot re-reads git; the section's age_seconds
#:     says how old the reading is.
DISK_HEAD_TTL_SECONDS = 10.0

#: How long one git call may take before it counts as "could not read".
#:   Who set it: the version 2 console build (D1), 2026-12-02.
#:   Why: a wedged git must not hold a snapshot; the reading then says it
#:     could not be read, with the reason.
#:   Measured from: nothing measured; the same bound dashboard._git_recent_commits
#:     and hq_push.ps_proc_start use for their subprocesses.
#:   When reached: the commit reads as unknown and the verdict says why.
GIT_TIMEOUT_SECONDS = 5.0

#: The shortest commit prefix two readings are compared on.
#:   Who set it: the version 2 console build (D1), 2026-12-02.
#:   Why: git's default abbreviation is 7; a shorter string could match two
#:     commits.
#:   Measured from: git's own default (core.abbrev auto, minimum 7).
#:   When reached: a reading shorter than this is "cannot tell", never a match.
COMMIT_PREFIX_MIN = 7

RUNNING_NOT_COVERED = (
    "The Stack's MCP server (sovereign-sse, port 3434) publishes no commit and no "
    "start time, so this panel cannot say what it loaded."
)


# The only reasons a git reading may give (HQ's review of D1, 2026-12-02,
# finding 1). git's own error text can carry a folder path and is never sent
# to a browser; every failure maps to one of these plain words.
GIT_NOT_FOUND = "git not found"
GIT_TIMED_OUT = "git timed out"
GIT_NOT_A_REPOSITORY = "not a repository"
GIT_EXITED_WITH_ERROR = "git exited with an error"
GIT_GAVE_NO_COMMIT = "git gave no commit"
GIT_REASONS = frozenset(
    {GIT_NOT_FOUND, GIT_TIMED_OUT, GIT_NOT_A_REPOSITORY, GIT_EXITED_WITH_ERROR, GIT_GAVE_NO_COMMIT}
)


def _git_out(repo: Path, *args: str) -> tuple[str | None, str | None]:
    """(stdout stripped, None) or (None, one of GIT_REASONS). Never raises,
    and never returns git's own words."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, GIT_TIMED_OUT
    except FileNotFoundError:
        return None, GIT_NOT_FOUND
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, GIT_EXITED_WITH_ERROR
    if proc.returncode != 0:
        if "not a git repository" in (proc.stderr or "").lower():
            return None, GIT_NOT_A_REPOSITORY
        return None, GIT_EXITED_WITH_ERROR
    return proc.stdout.strip(), None


def git_head_state(repo: Path) -> dict:
    """{"commit": full sha | None, "dirty": bool | None, "reason": one of
    GIT_REASONS | None}.

    `dirty` checks TRACKED files only, as the bridge does (untracked scratch
    would peg it true for ever). Never raises."""
    sha, why = _git_out(repo, "rev-parse", "HEAD")
    if not sha or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        return {"commit": None, "dirty": None, "reason": why or GIT_GAVE_NO_COMMIT}
    status, why = _git_out(repo, "status", "--porcelain", "--untracked-files=no")
    return {"commit": sha, "dirty": (bool(status) if status is not None else None), "reason": why}


def _ps_start_to_utc(text) -> datetime | None:
    """`ps -o lstart=` text (UTC, C locale), e.g. "Tue Dec  1 16:35:02 2026"."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        dt = datetime.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc)


def capture_loaded(repo: Path, pid: int, proc_start=None) -> dict:
    """What THIS process loaded, read once. Called by dashboard_web at import.

    `proc_start(pid)` returns `ps -o lstart=` text in UTC (hq_push.ps_proc_start
    in production; a test passes its own). The repository path stays on the
    server: it is kept here for the disk reading and never serialised."""
    head = git_head_state(repo)
    started = None
    started_reason = None
    if proc_start is None:
        started_reason = "no process-start reader was given"
    else:
        try:
            raw = proc_start(pid)
        except Exception as exc:  # noqa: BLE001 - a reading, never a crash
            raw = None
            started_reason = f"the process start could not be read: {type(exc).__name__}"
        started = _ps_start_to_utc(raw)
        if started is None and started_reason is None:
            started_reason = "the process start could not be read from ps"
    return {
        "repo": Path(repo),
        "commit": head["commit"],
        "dirty": head["dirty"],
        "reason": head["reason"],
        "process_started_at": started,
        "process_started_reason": started_reason,
        "code_loaded_at": _now(),
    }


def _stack_moment(moment: datetime | None) -> dict | None:
    """A moment as Stack time (stack_time.stack_time's four fields, or its
    form with "unavailable"), or None when there is no moment."""
    if moment is None:
        return None
    from .stack_time import stack_time  # late: keeps this module's imports light

    return stack_time(moment)


# ── The bridge's served-before-HEAD reason, in the console's own words ──────
#
# The bridge's served_predates_head_reason is free text, and some of its forms
# carry git's own error output and a folder path (bridge.py
# _served_predates_head, "git metadata unreadable: <git's words>"). The
# console never forwards it (round 1 review of the version 2 console, DA11 a;
# HQ's ruling 2026-12-02: every place the console forwards it, the older
# `bridge_heartbeat` key included). Instead it recognises the shapes the
# bridge writes, by their fixed opening words only, and says each in a fixed
# plain sentence of its own; nothing after the opening words is ever read
# into the answer. A reason that matches no known shape, or does not fit the
# flag it came with, reads "reason not shown" and nothing more.
PREDATES_REASON_NOT_SHOWN = "reason not shown"

# (flag the shape belongs to, how it is matched, the console's sentence).
# "eq" = the whole part equals the text; "pre" = the part starts with it.
_PREDATES_SHAPES: tuple[tuple[bool | None, str, str, str], ...] = (
    (True, "pre", "service started ", "the service started before HEAD's commit"),
    (True, "pre", "HEAD ", "HEAD is not the commit the service loaded"),
    (
        True,
        "eq",
        "working tree dirty at service start",
        "the working tree was dirty at service start",
    ),
    (True, "eq", "working tree dirty", "the working tree is dirty now"),
    (
        False,
        "pre",
        "service started ",
        "the service started at or after HEAD's commit, HEAD is the commit it loaded, "
        "and the working tree was clean at start and now",
    ),
    (None, "eq", "service start time unknown", "the service start time is unknown"),
    (
        None,
        "eq",
        "HEAD has not been read since service start",
        "HEAD has not been read since the service started",
    ),
    (None, "pre", "HEAD reading is stale", "the HEAD reading is stale"),
    (None, "pre", "git metadata unreadable", "git metadata could not be read"),
    (
        None,
        "pre",
        "the commit the service loaded is unknown",
        "the commit the service loaded is unknown",
    ),
    (
        None,
        "eq",
        "working tree state at service start unknown",
        "the working tree state at service start is unknown",
    ),
    (None, "pre", "working tree state unreadable", "the working tree state could not be read"),
    (None, "pre", "served_predates_head could not be derived", "the bridge could not derive it"),
)

# Each True-shape part must also carry the words that tell its two "starts
# with" shapes apart, so a part is never read as the wrong one.
_PREDATES_TRUE_MARKERS = {
    "the service started before HEAD's commit": " before HEAD ",
    "HEAD is not the commit the service loaded": " is not the commit the service loaded, ",
}
_PREDATES_FALSE_MARKER = " at or after HEAD "
_PREDATES_OWN_WORDS: dict[bool | None, frozenset[str]] = {
    flag: frozenset(plain for f, _how, _words, plain in _PREDATES_SHAPES if f is flag)
    for flag in (True, False, None)
}


def plain_predates_reason(flag, text) -> str | None:
    """The console's own sentence for the bridge's served-before-HEAD reason.

    None when the bridge sent no reason (a bridge older than the field);
    otherwise one fixed sentence per recognised part, or "reason not shown".
    Never a word of the bridge's text beyond the fixed opening it matched."""
    if text is None:
        return None
    if not isinstance(text, str) or flag not in (True, False, None):
        return PREDATES_REASON_NOT_SHOWN
    # Already the console's own words (read_running reads the projection that
    # fetch_bridge_heartbeat has already put in these words): returned as is.
    if text == PREDATES_REASON_NOT_SHOWN or all(
        p in _PREDATES_OWN_WORDS.get(flag, ()) for p in text.split("; ")
    ):
        return text
    parts = text.split("; ") if flag is True else [text]
    said: list[str] = []
    for part in parts:
        sentence = None
        for shape_flag, how, words, plain in _PREDATES_SHAPES:
            if shape_flag is not flag:
                continue
            if (how == "eq" and part == words) or (how == "pre" and part.startswith(words)):
                marker = _PREDATES_TRUE_MARKERS.get(plain) if flag is True else None
                if marker is not None and marker not in part:
                    continue
                if flag is False and _PREDATES_FALSE_MARKER not in part:
                    continue
                sentence = plain
                break
        if sentence is None:
            return PREDATES_REASON_NOT_SHOWN
        said.append(sentence)
    return "; ".join(said)


_COMMIT_HEX = re.compile(r"^[0-9a-f]{7,64}$")
_VERSION_TEXT = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,31}$")


def _valid_commit(value) -> str | None:
    """A commit reading from outside this process: 7 to 64 lowercase hex
    characters, else None ("cannot tell")."""
    if isinstance(value, str) and _COMMIT_HEX.fullmatch(value.strip().lower()):
        return value.strip().lower()
    return None


def _same_commit(a, b) -> bool | None:
    """True/False on two readings by prefix, None when either is unknown."""
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    a, b = a.strip().lower(), b.strip().lower()
    if len(a) < COMMIT_PREFIX_MIN or len(b) < COMMIT_PREFIX_MIN:
        return None
    return a.startswith(b) or b.startswith(a)


def _short(sha) -> str | None:
    return sha[:COMMIT_PREFIX_MIN] if isinstance(sha, str) and sha else None


def _disk_head(repo: Path) -> dict:
    """git HEAD of the repository on disk, cached, and single-flight (HQ's
    review of D1, finding 3): requests arriving together run ONE git, and a
    failure or a timeout is cached like a success, so a stuck git is not
    started again on every request until the TTL runs out."""
    key = f"disk_head:{repo}"
    hit = _cache_get(key, DISK_HEAD_TTL_SECONDS)
    if hit is not None:
        return hit[0]
    with _single_flight(key):
        hit = _cache_get(key, DISK_HEAD_TTL_SECONDS)
        if hit is not None:
            return hit[0]
        try:
            reading = git_head_state(repo)
        except Exception:  # noqa: BLE001 - a reading, never a crash
            reading = {"commit": None, "dirty": None, "reason": GIT_EXITED_WITH_ERROR}
        reading = {**reading, "age_seconds": 0.0}
        _cache_put(key, reading)
        return reading


def read_running(loaded: dict) -> dict:
    """The WHAT IS RUNNING section. `loaded` is capture_loaded's answer.

    `agree` is True only when every reading was taken and is clean: the three
    commits match, neither tree has uncommitted changes, and the bridge says
    it does not predate HEAD. A difference among the readings that were
    taken makes it False, and the words say which. Otherwise, a reading that
    could not be taken makes it None, "cannot tell", and the words name it.
    `complete` is True only when every reading was taken, so a missing
    reading is never hidden by a difference either (HQ's review of D1,
    finding 2, and its second message)."""
    disk = _disk_head(loaded["repo"])
    hb = fetch_bridge_heartbeat()
    hb_ok = isinstance(hb, dict)

    console_c = loaded.get("commit")
    disk_c = disk.get("commit")
    stack_c = _valid_commit(hb.get("source_commit")) if hb_ok else None

    console_vs_disk = _same_commit(console_c, disk_c)
    stack_vs_disk = _same_commit(stack_c, disk_c)
    loaded_dirty = loaded.get("dirty")
    disk_dirty = disk.get("dirty")
    predates = hb.get("served_predates_head") if hb_ok else None
    if not isinstance(predates, bool):
        predates = None
    # The console's own words, never the bridge's text (review DA11 a).
    predates_reason = (
        plain_predates_reason(predates, hb.get("served_predates_head_reason")) if hb_ok else None
    )

    lines: list[str] = []
    if console_c is None:
        lines.append(f"Cannot tell what the console loaded: {loaded.get('reason') or 'unknown'}.")
    if disk_c is None:
        lines.append(f"Cannot tell what is on disk: {disk.get('reason') or 'unknown'}.")
    if not hb_ok:
        lines.append("Cannot tell what the Stack serves: the bridge heartbeat could not be read.")
    elif stack_c is None:
        lines.append("Cannot tell what the Stack serves: its heartbeat names no valid commit.")

    if console_vs_disk is False:
        lines.append(
            f"The console is not running the commit on disk: it loaded {_short(console_c)} "
            f"when its process started; the disk now has {_short(disk_c)}. "
            "The console has not been restarted since."
        )
    if stack_vs_disk is False:
        lines.append(
            f"The Stack is not serving the commit on disk: it serves {_short(stack_c)}; "
            f"the disk now has {_short(disk_c)}."
        )
    if loaded_dirty is True:
        lines.append("The console loaded a tree with uncommitted changes to tracked files.")
    elif loaded_dirty is None and console_c is not None:
        lines.append(
            "Cannot tell whether the console loaded uncommitted changes: "
            f"{loaded.get('reason') or 'unknown'}."
        )
    if disk_dirty is True:
        lines.append("The disk has uncommitted changes to tracked files.")
    elif disk_dirty is None and disk_c is not None:
        lines.append(
            f"Cannot tell whether the disk has uncommitted changes: {disk.get('reason') or 'unknown'}."
        )
    if hb_ok:
        if predates is True:
            lines.append(
                f"The bridge itself says it predates HEAD: {predates_reason or 'no reason given'}."
            )
        elif predates is None:
            lines.append(
                "The bridge could not say whether it predates HEAD"
                + (f": {predates_reason}." if predates_reason else ".")
            )

    readings = (console_vs_disk, stack_vs_disk)
    flags = (loaded_dirty, disk_dirty, predates)
    # HQ's second message on finding 2: a difference that WAS read is never
    # hidden by a reading that was not, and the reverse. `complete` carries
    # the second fact on its own, so the page can say both.
    complete = None not in readings and None not in flags
    if False in readings or True in flags:
        agree = False
    elif not complete:
        agree = None
    else:
        agree = True

    if agree is True:
        lines.insert(
            0,
            f"All three agree: the console, the Stack and the disk are on {_short(disk_c)}.",
        )

    version = hb.get("version") if hb_ok else None
    version = str(version) if isinstance(version, (str, int, float)) else None
    if version is not None and not _VERSION_TEXT.fullmatch(version):
        version = None
    service_start = _parse_ts(hb.get("service_start_time")) if hb_ok else None
    return {
        "source": (
            "the console process (its commit read once at start), the bridge heartbeat "
            "(no auth), and git HEAD of the console's repository"
        ),
        "agree": agree,
        "complete": complete,
        "verdict": lines,
        "console": {
            "commit": _short(console_c),
            "dirty_at_load": loaded_dirty,
            "process_started": _stack_moment(loaded.get("process_started_at")),
            "process_started_reason": loaded.get("process_started_reason"),
            "code_loaded": _stack_moment(loaded.get("code_loaded_at")),
        },
        "stack": {
            "reachable": hb_ok,
            "commit": _short(stack_c),
            "version": version,
            "service_started": _stack_moment(service_start),
            "served_predates_head": predates,
            "served_predates_head_reason": predates_reason,
            "heartbeat_age_seconds": hb.get("age_seconds") if hb_ok else None,
        },
        "disk": {
            "commit": _short(disk_c),
            "dirty": disk_dirty,
            "reason": disk.get("reason"),
        },
        "not_covered": RUNNING_NOT_COVERED,
        "age_seconds": disk.get("age_seconds"),
    }


# ── GOVERNANCE, READ-ONLY (version 2 console, 2026-12-02, piece D2) ─────────
#
# (a) Proposals waiting in each connector's queue, as METADATA ONLY: which
# queue, how old, its status, the tool it names and the tool it targets, and
# whether it is claim-bearing. Never a body, a title, a domain, an id, a seat
# name or any other word a proposal file carries: each file is parsed here and
# only the fields named in _PROPOSAL_FIELDS are looked at.
#
# WHY THIS READS THE FILES ITSELF, against gate_census's rule 1 ("never a
# second source of truth"): the drain console's dispatcher
# (bridge_core.cli._SubstrateOps) builds the grok queue from a context pinned
# to the home folder at import (grok_bridge/__init__.py), so it does not follow
# the Stack's root, and both list readers create the queue folder before
# reading it. From a console process that is a read of the wrong folder in a
# test and a write in any run. So the files are read here, under the Stack's
# root, with the same discovery shape gate_census uses (any folder holding a
# pending_writes/ is a queue) and the same field names the list readers use;
# tests/test_dashboard_v2_build.py holds the counts equal to the openai drain's
# own list on the same files. Nothing here creates a folder.
#
# (b) Standing policies from the Stack's own policy reader
# (policies.PolicyRegistry over <root>/policies/policies.jsonl): id, title (the
# reader's own _law_title, the first clause the doors print), the date the
# policy was first set (owner's local date), and how many versions it has.
#
# (c) Alarms and gates (halts, honks, signals, the arrival gate) stay in the
# panels that already show them; nothing here touches them.
#
# Nothing in this section acts, and nothing it returns can be used to act: no
# proposal id, no file name, no path inside a queue.

#: How long one governance reading is reused.
#:   Who set it: the version 2 console build (D2), 2026-12-02.
#:   Why: the page polls every 3 s and a queue held 123 proposals on
#:     2026-08-28 (gate_census docstring); parsing every one each poll buys
#:     nothing a person can see.
#:   Measured from: that count; the heartbeat reader's own 20 s TTL beside it.
#:   When reached: the next snapshot re-reads; the section's age_seconds says
#:     how old the reading is.
GOVERNANCE_TTL_SECONDS = 15.0

#: How many waiting proposals one queue lists row by row.
#:   Who set it: the version 2 console build (D2), 2026-12-02.
#:   Why: the snapshot rides every 3 s poll; the counts, the oldest age and the
#:     per-status numbers cover the whole queue whatever this is.
#:   Measured from: the 123-proposal backlog of 2026-08-28 (gate_census
#:     docstring): 25 rows shows the oldest fifth of a backlog that size.
#:   When reached: the oldest rows are listed, and `rows_shown`,
#:     `rows_truncated` and `pending` say how many were left out.
GOVERNANCE_ROWS_PER_QUEUE = 25

#: A proposal file larger than this is counted as unreadable, not parsed.
#:   Who set it: the version 2 console build (D2), 2026-12-02.
#:   Why: a queue file is one proposal; a huge one would be read on every
#:     refresh.
#:   Measured from: the proposal shape in bridge_core.pending_writes (a dict
#:     of short fields plus the call's arguments); 1 MiB is far above it.
#:   When reached: the file is not parsed and counts under `over_size_cap`
#:     (beside `size_cap_bytes`), so the reply says the cap was reached.
PROPOSAL_FILE_MAX_BYTES = 1024 * 1024

_PROPOSAL_FIELDS = ("status", "timestamp", "tool", "commit_target")
# The shapes and lengths a value read from a file must have before this page
# repeats it (tool and target names 64, queue folder names 64, status words 32,
# policy ids 120, the bridge's version text 32).
#   Who set them: the version 2 console build (D1, D2), 2026-12-02, after HQ's
#     review of D1 asked that no unbounded outside text reach the page.
#   Why: these values come from files and the heartbeat, not from code.
#   Measured from: the names the code writes: tool names are short snake_case
#     (server.py), policy ids are pol_YYYYMMDD_ plus a 40-character slug
#     (policies._SLUG_MAX_LEN), versions are like 2.0.0; each bound is well
#     above those.
#   When reached: the value is shown as "unrecognized" ("unrecognized queue",
#     "unrecognized id") or, for the version, not shown.
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_QUEUE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_STATUS_WORD = re.compile(r"^[a-z][a-z_]{0,31}$")
_POLICY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")


def _tool_word(value) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and _TOOL_NAME.fullmatch(value) else "unrecognized"


def _read_queue(pending_dir: Path, now: datetime) -> dict:
    from .gate_census import _BOOKKEEPING_TOOLS

    names = sorted(n for n in os.listdir(pending_dir) if n.endswith(".json"))
    by_status: dict[str, int] = {}
    unreadable = 0
    over_cap = 0
    waiting: list[dict] = []
    for name in names:
        path = pending_dir / name
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("not a regular proposal file")
            if st.st_size > PROPOSAL_FILE_MAX_BYTES:
                over_cap += 1
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            unreadable += 1
            continue
        fields = {k: data.get(k) for k in _PROPOSAL_FIELDS}
        del data  # nothing below may reach any other field
        raw_status = fields["status"]
        status = (
            raw_status
            if isinstance(raw_status, str) and _STATUS_WORD.fullmatch(raw_status)
            else "unrecognized"
        )
        by_status[status] = by_status.get(status, 0) + 1
        if status != "pending":
            continue
        filed = _parse_ts(fields["timestamp"]) if isinstance(fields["timestamp"], str) else None
        age = (now - filed).total_seconds() if filed is not None else None
        if age is not None and age < 0:
            age = None  # a future stamp is a wrong clock, never "filed just now"
        tool = _tool_word(fields["tool"])
        waiting.append(
            {
                "status": status,
                "age_seconds": round(age) if age is not None else None,
                "filed_utc": (
                    filed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                    if filed is not None
                    else None
                ),
                "tool": tool,
                "target": _tool_word(fields["commit_target"]),
                "claim_bearing": tool not in _BOOKKEEPING_TOOLS,
            }
        )
    waiting.sort(key=lambda r: (r["age_seconds"] is None, -(r["age_seconds"] or 0)))
    ages = [r["age_seconds"] for r in waiting if r["age_seconds"] is not None]
    rows = waiting[:GOVERNANCE_ROWS_PER_QUEUE]
    return {
        "files": len(names),
        "unreadable": unreadable,
        "over_size_cap": over_cap,
        "size_cap_bytes": PROPOSAL_FILE_MAX_BYTES,
        "by_status": dict(sorted(by_status.items(), key=lambda kv: (-kv[1], kv[0]))),
        "pending": len(waiting),
        "pending_claim_bearing": sum(1 for r in waiting if r["claim_bearing"]),
        "oldest_pending_age_seconds": max(ages) if ages else None,
        "rows": rows,
        "rows_shown": len(rows),
        "rows_truncated": len(waiting) > len(rows),
    }


def _read_proposal_queues(root: Path, now: datetime) -> dict:
    try:
        candidates = sorted(os.listdir(root)) if root.is_dir() else []
    except OSError:
        # Fixed words only: an OS error's text names the folder.
        return {"status": "absent", "reason": "the Stack's root could not be listed"}
    queues: list[dict] = []
    for name in candidates:
        pending_dir = root / name / "pending_writes"
        if not pending_dir.is_dir():
            continue
        label = name if _QUEUE_NAME.fullmatch(name) else "unrecognized queue"
        try:
            entry = _read_queue(pending_dir, now)
        except OSError:
            # os.listdir raises on a locked folder (Path.glob would swallow it
            # and read the queue as empty, the false-clean gate_census names).
            queues.append(
                {"queue": label, "status": "unmeasured", "reason": "the queue could not be listed"}
            )
            continue
        queues.append({"queue": label, "status": "measured", **entry})
    if not queues:
        return {"status": "absent", "reason": "no proposal queues under the Stack's root"}
    measured = [q for q in queues if q["status"] == "measured"]
    return {
        "status": "measured",
        "queues": queues,
        "total_pending": sum(q["pending"] for q in measured),
        "total_claim_bearing": sum(q["pending_claim_bearing"] for q in measured),
        "any_unmeasured": len(measured) != len(queues),
    }


def _read_policies(root: Path) -> dict:
    from .policies import PolicyRegistry, _law_title, _local_date

    path = root / "policies" / "policies.jsonl"
    if not path.is_file():
        return {"status": "absent", "reason": "no policy registry under the Stack's root"}
    try:
        records = PolicyRegistry(path).load_records()
    except (OSError, UnicodeDecodeError):
        return {"status": "absent", "reason": "the policy registry could not be read"}
    first: dict[str, dict] = {}
    latest: dict[str, dict] = {}
    versions: dict[str, int] = {}
    for rec in records:
        pid = rec["policy_id"]
        first.setdefault(pid, rec)
        latest[pid] = rec
        versions[pid] = versions.get(pid, 0) + 1
    active = [pid for pid, rec in latest.items() if rec.get("status") == "active"]
    active.sort(key=lambda pid: stamp_key(first[pid].get("timestamp")))
    return {
        "status": "measured",
        "active": [
            {
                "id": pid if _POLICY_ID.fullmatch(str(pid)) else "unrecognized id",
                "title": _law_title(latest[pid].get("statement")),
                "set_date": _local_date(first[pid].get("timestamp")),
                "versions": versions[pid],
            }
            for pid in active
        ],
        "active_count": len(active),
        "retired_count": len(latest) - len(active),
    }


def read_governance() -> dict:
    """The GOVERNANCE panel: proposal-queue metadata and standing policies."""
    hit = _cache_get("governance", GOVERNANCE_TTL_SECONDS)
    if hit is not None:
        return hit[0]
    with _single_flight("governance"):
        hit = _cache_get("governance", GOVERNANCE_TTL_SECONDS)
        if hit is not None:
            return hit[0]
        return _read_governance_uncached()


def _read_governance_uncached() -> dict:
    root = _sovereign_root()
    result = {
        "source": (
            "proposal queues (<root>/*/pending_writes/*.json; status, time and tool "
            "fields only) and the policy registry (<root>/policies/policies.jsonl)"
        ),
        "proposals": _read_proposal_queues(root, _now()),
        "policies": _read_policies(root),
        "age_seconds": 0.0,
    }
    _cache_put("governance", result)
    return result


# ── SEATS (version 2 console, 2026-12-02, piece D3) ─────────────────────────
#
# The seats the bridge knows, from its own store: the seat registry at
# <root>/hq/seats/registry.json (bridge/seat_identity.py registry_path, the
# owner's own switch). Per seat: its name, whether it is enabled, the scope
# the seat path grants, and when it was last seen. Never a token, a capability id, a pid, an environment or anything else
# a registry entry carries: only the fields named here are looked at.
#
# Read with the bridge's own hardening (seat_identity._read_registry_bytes and
# load_registry), copied because the console cannot import the bridge: open
# once with O_NONBLOCK (a FIFO there once hung the bridge), fstat the open
# descriptor and require a regular file, read at most the cap plus one byte,
# refuse a duplicate key (json is last-wins, and the dropped half could be a
# disable), and bound the nesting depth. Any failure reads as absent, with a
# plain reason, never as "no seats".
#
# `enabled` is True only for an explicit JSON true, as the bridge decides it.
# `scope` is the seat path's scope: the bridge grants every seat
# SEAT_SCOPES (seat_identity.py); the registry carries no per-seat scope. The
# copy below is held to the bridge's by a test that parses that file.
# `last_seen` is None for every seat: the bridge writes each seat request as a
# seat-auth line to its own stderr log, not to a store, so there is no source
# for it, and the section says so.
#
# The other store of grants, session_tokens.db (scoped passes from the arrival
# flow), is deliberately not listed here (HQ's ruling on the open choice,
# 2026-12-02: registry only).

#: The scope the bridge's seat path grants every seat (bridge/seat_identity.py
#: SEAT_SCOPES), copied; tests/test_dashboard_v2_build.py holds it equal.
SEAT_SCOPES = ("read", "write")

#: The largest registry file read.
#:   Who set it: the bridge (seat_identity.REGISTRY_MAX_BYTES, 64 KiB: "a
#:     hand-written file listing a handful of terminals"); copied here
#:     by the version 2 console build (D3), 2026-12-02.
#:   When reached: the section is absent with the reason "over the size cap".
SEAT_REGISTRY_MAX_BYTES = 64 * 1024

#: The deepest nesting a registry may have (seat_identity.REGISTRY_MAX_DEPTH,
#: copied for the same reason; reached: absent, "could not be read").
SEAT_REGISTRY_MAX_DEPTH = 12

#: How many seats are listed.
#:   Who set it: the version 2 console build (D3), 2026-12-02.
#:   Why: the snapshot rides every 3 s poll; a registry is a handful of seats.
#:   Measured from: the bridge's own description of the file (a handful of
#:     terminals); 50 is far above it.
#:   When reached: the first 50 by name are listed and `seats_truncated` and
#:     `count` say how many there are.
SEATS_LISTED_MAX = 50

# The shape a seat name from the registry must have before this page repeats
# it: the BRIDGE'S OWN rule for a seat name, seat_identity.SEAT_HEADER_VALUE_RE
# (lowercase letters, digits and dashes, 3 to 64 characters), copied because
# the console cannot import the bridge and held equal to it by a test that
# reads the bridge's source. Who: the version 2 console build, D3, narrowed to
# the bridge's rule on review round 1 (2026-12-02), because a wider shape let a
# token-shaped name through. When reached: the name shows as "unrecognized seat
# name". A seat's other free-text fields (substrate, kind) are not sent at all:
# only name, enabled, scope and last seen are sent.
_SEAT_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")

SEATS_LAST_SEEN_NOTE = (
    "last seen is not recorded: the bridge writes each seat request to its own "
    "log, not to a store this console can read"
)


class _SeatRegistryRefused(ValueError):
    """The registry file could not be read as a registry."""


def _seat_registry_no_duplicates(pairs):
    seen = set()
    for key, _ in pairs:
        if key in seen:
            raise _SeatRegistryRefused("duplicate key")
        seen.add(key)
    return dict(pairs)


def _seat_registry_depth_ok(value, budget: int) -> bool:
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > budget:
            return False
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return True


def _read_seat_registry(path: Path) -> dict:
    """The parsed registry, or raises _SeatRegistryRefused / OSError."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _SeatRegistryRefused("not a regular file")
        chunks: list[bytes] = []
        remaining = SEAT_REGISTRY_MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if len(raw) > SEAT_REGISTRY_MAX_BYTES:
        raise _SeatRegistryRefused("over the size cap")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_seat_registry_no_duplicates)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, _SeatRegistryRefused):
            raise
        raise _SeatRegistryRefused("not valid JSON") from None
    if not isinstance(data, dict) or not _seat_registry_depth_ok(data, SEAT_REGISTRY_MAX_DEPTH):
        raise _SeatRegistryRefused("not a registry")
    if not isinstance(data.get("seats"), dict):
        raise _SeatRegistryRefused("no seats table")
    return data


def read_seats() -> dict:
    """The SEATS panel, from the bridge's seat registry. Never raises."""
    path = _sovereign_root() / "hq" / "seats" / "registry.json"
    base = {
        "source": "the bridge's seat registry (<root>/hq/seats/registry.json)",
        "age_seconds": _mtime_age(path),
    }
    if not os.path.lexists(path):
        return {**base, "status": "absent", "reason": "no seat registry under the Stack's root"}
    try:
        data = _read_seat_registry(path)
    except _SeatRegistryRefused as exc:
        # Fixed words only (the refusals above), never the file's content.
        return {**base, "status": "absent", "reason": f"the seat registry could not be read: {exc}"}
    except OSError:
        return {**base, "status": "absent", "reason": "the seat registry could not be read"}

    rows: list[dict] = []
    for name, entry in data["seats"].items():
        entry = entry if isinstance(entry, dict) else {}
        rows.append(
            {
                "name": name if _SEAT_NAME.fullmatch(name) else "unrecognized seat name",
                "enabled": entry.get("enabled") is True,
                "scope": list(SEAT_SCOPES),
                "last_seen": None,
            }
        )
    rows.sort(key=lambda r: r["name"])
    listed = rows[:SEATS_LISTED_MAX]
    return {
        **base,
        "status": "measured",
        "seats": listed,
        "count": len(rows),
        "enabled_count": sum(1 for r in rows if r["enabled"]),
        "seats_truncated": len(rows) > len(listed),
        "last_seen_note": SEATS_LAST_SEEN_NOTE,
    }
